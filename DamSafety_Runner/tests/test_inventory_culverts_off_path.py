"""3.193.0: inventory culverts off the traced flow path (core/culvert_guess.inventory_crossings).

Absaraka DWR-2801 (PR #826 4 m run): of the 12 pack NBI structures in the wet area, 2 were
modelled, the two near the single traced flow path. NBI 9123230 (35th St SE, 9.8 ft of water
upstream) and 9122221 (34th St SE) were left out, and the pack breaklines held their roads as
walls. Every inventory culvert inside the domain on a road / rail line is now a crossing."""
import inspect
import math

from nd_breach_runner.tests.registry import test as register

FT = 0.3048


def _nbi(no, x, y, span_m=3.4, spans=2, culvert=True):
    from nd_breach_runner.core import culvert_guess as cg
    return cg.inventory_record({"STRUCTURE_NUMBER_008": "00000000" + no,
                                "STRUCTURE_TYPE_043B": "19" if culvert else "02",
                                "MAIN_UNIT_SPANS_045": spans,
                                "MAX_SPAN_LEN_MT_048": span_m}, (x, y))


ROAD_EW = [(0.0, 100.0), (1000.0, 100.0)]          # an east-west road at y = 100


@register
def inventory_culvert_on_a_road_off_the_trace_is_a_crossing():
    from nd_breach_runner.core import culvert_guess as cg
    inv = [_nbi("9123230", 500.0, 112.0)]
    rows, notes = cg.inventory_crossings([], inv, [ROAD_EW], (0, 0, 1000, 1000))
    assert len(rows) == 1, rows
    g = rows[0]
    assert g["from_inventory"] and abs(g["xy"][0] - 500.0) < 1e-6 and abs(g["xy"][1] - 100.0) < 1e-6
    (ax, ay), (bx, by) = g["line"]
    assert abs(ax - bx) < 1e-6 and abs(abs(by - ay) - 12.0) < 1e-6, g["line"]   # across the road
    assert abs(g["chan_dir"][0]) < 1e-9 and abs(abs(g["chan_dir"][1]) - 1.0) < 1e-9
    assert any("1 placed" in n for n in notes), notes
    sized, _n = cg.match_inventory(rows, inv, 75.0)
    m = sized[0]
    assert m["source"] == "NBI 9123230" and m["surveyed"] is True and m["barrels"] == 2
    assert abs(m["width_m"] - 3.4) < 5e-3 and abs(m["match_m"] - 12.0) < 0.05
    assert cg.matched_structures(sized), "a matched off-path culvert is cut like any other"


@register
def inventory_crossings_skip_outside_domain_bridges_and_far_from_roads():
    from nd_breach_runner.core import culvert_guess as cg
    inv = [_nbi("1", 1500.0, 100.0),                       # outside the domain
           _nbi("2", 300.0, 105.0, culvert=False),          # a bridge: the LiDAR has the opening
           _nbi("3", 700.0, 400.0)]                         # 300 m from any road
    rows, notes = cg.inventory_crossings([], inv, [ROAD_EW], (0, 0, 1000, 1000))
    assert rows == [], rows
    assert any("1 more not within 30 m" in n for n in notes), notes


@register
def inventory_crossings_leave_a_flow_path_candidate_to_match_inventory():
    from nd_breach_runner.core import culvert_guess as cg
    existing = {"name": "guess: road 1 crosses channel 1", "kind": "culvert", "line":
                [(494.0, 100.0), (506.0, 100.0)], "xy": (500.0, 100.0)}
    inv = [_nbi("9117181", 540.0, 104.0)]
    rows, _n = cg.inventory_crossings([existing], inv, [ROAD_EW], None)
    assert len(rows) == 1 and rows[0]["name"] == existing["name"]


@register
def inventory_crossings_one_per_record_and_no_doubles():
    from nd_breach_runner.core import culvert_guess as cg
    inv = [_nbi("10", 200.0, 98.0), _nbi("10", 205.0, 99.0), _nbi("11", 800.0, 90.0)]
    rows, _n = cg.inventory_crossings([], inv, [ROAD_EW, [(800.0, 0.0), (800.0, 50.0)]],
                                      (0, 0, 1000, 1000))
    xs = sorted(round(r["xy"][0]) for r in rows)
    assert xs == [200, 800], xs                 # the second record 5 m away is the same crossing
    assert all(math.isfinite(c) for r in rows for p in r["line"] for c in p)


@register
def workflow_places_inventory_culverts_off_the_trace_by_default():
    from nd_breach_runner.core import workflow
    st = workflow.RunSettings()
    assert st.culvert_inventory_all is True
    src = inspect.getsource(workflow)
    i = src.index("inventory_crossings(")
    j = src.index("match_inventory(candidates", i)
    assert i < j, "off-path inventory crossings must be placed before match_inventory sizes them"
    assert "boann_breaklines" in src[i - 600:i]
