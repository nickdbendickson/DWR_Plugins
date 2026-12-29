"""damsuite/loss.py: a signed-off fatality rate table that has no rate for a (severity, warning
band) cell with people in it gives NO fatality total, not a total with that cell's people left out.

`estimate()` handled such a cell with `total = None if total is None else total`, which changes
nothing: the cell's population at risk was dropped from the sum while the result still carried a
number with rates_ok=True, so `estimate_text()` printed "loss of life (signed-off rates): N" for an
estimate that had skipped people. The docstring says the total is None until a rate table is
signed off; a table with a hole is not one that covers the flood. The total is now None, the
report line says "not estimated", and the per-cell population, rates and fatalities are still
there for the cells that do have a rate.

The same fix as nd_hazard 29a56ac (2026-12-20, its audit #102), which named this file as still
carrying the defect. Synthetic rows; pure Python, no QGIS needed.

    python3 DamSafety_Hazard/tests/test_loss_partial_rates.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from DamSafety_Hazard.damsuite import loss as LO  # noqa: E402

# two flooded structures in two different (severity, band) cells, 10 people each at night
ROWS = [{"depth_ft": 12.0, "velocity_fts": 6.0, "arrival_min": 120.0, "pop2amu65": 10},
        {"depth_ft": 2.0, "velocity_fts": 0.2, "arrival_min": 5.0, "pop2amu65": 10}]


def _cells():
    a = (LO.severity(12.0, 6.0), LO.warning_band(120.0))
    b = (LO.severity(2.0, 0.2), LO.warning_band(5.0))
    assert a[0] and b[0] and a != b, (a, b)
    return a, b


def test_a_rate_table_missing_a_cell_gives_no_fatality_total():
    a, b = _cells()
    partial = {"signed_off_by": "An Engineer", "source": "test",
               "rates": {"{}/{}".format(*a): 0.1}}          # cell b has no rate
    est = LO.estimate(ROWS, "night", partial)
    assert est["rates_ok"] is True and est["par"] == 20.0 and est["wet"] == 2
    # the cell that has a rate is still worked out; the one without is marked as such
    assert est["cells"][a]["fatalities"] == 1.0 and est["cells"][a]["rate"] == 0.1
    assert est["cells"][b]["fatalities"] is None and est["cells"][b]["rate"] is None
    # the whole-estimate total is NOT a number: one cell's people were never rated
    assert est["fatalities"] is None, est["fatalities"]
    text = "\n".join(LO.estimate_text(est))
    assert "loss of life: not estimated" in text, text
    assert "loss of life (signed-off rates)" not in text, text
    both = LO.both_times(ROWS, partial)
    assert both["day"]["fatalities"] is None and both["night"]["fatalities"] is None


def test_the_missing_cell_can_come_first_or_last():
    # the total must be None whichever cell the loop meets first (cells keep insertion order)
    a, b = _cells()
    for rows in (ROWS, ROWS[::-1]):
        for have in (a, b):
            partial = {"signed_off_by": "An Engineer", "rates": {have: 0.5}}
            est = LO.estimate(rows, "night", partial)
            assert est["fatalities"] is None, (rows, have, est["fatalities"])
            assert est["cells"][have]["fatalities"] == 5.0


def test_a_flooded_cell_with_nobody_in_it_still_needs_a_rate():
    # the rule is "every cell the flood fills has a rate": a flooded structure that holds nobody at
    # night is still a cell, and without a rate for it there is no total (the safe side)
    a, b = _cells()
    rows = [{"depth_ft": 12.0, "velocity_fts": 6.0, "arrival_min": 120.0,
             "pop2amu65": 0, "pop2amo65": 0},
            {"depth_ft": 2.0, "velocity_fts": 0.2, "arrival_min": 5.0, "pop2amu65": 10}]
    est = LO.estimate(rows, "night", {"signed_off_by": "An Engineer", "rates": {b: 0.1}})
    assert est["cells"][a]["par"] == 0.0 and est["cells"][a]["rate"] is None
    assert est["fatalities"] is None, est["fatalities"]
    # with a rate for that cell the total is the other cell's
    est = LO.estimate(rows, "night", {"signed_off_by": "An Engineer", "rates": {a: 0.5, b: 0.1}})
    assert est["fatalities"] == 1.0, est["fatalities"]


def test_a_complete_rate_table_still_gives_the_sum():
    a, b = _cells()
    full = {"signed_off_by": "An Engineer",
            "rates": {"{}/{}".format(*a): 0.1, "{}/{}".format(*b): 0.02}}
    est = LO.estimate(ROWS, "night", full)
    assert est["rates_ok"] is True
    assert abs(est["fatalities"] - (10 * 0.1 + 10 * 0.02)) < 1e-9, est["fatalities"]
    assert est["cells"][a]["fatalities"] == 1.0 and abs(est["cells"][b]["fatalities"] - 0.2) < 1e-9
    assert "loss of life (signed-off rates): 1.2" in "\n".join(LO.estimate_text(est))
    # a rate of zero is a rate: the cell counts as covered
    zero = {"signed_off_by": "An Engineer", "rates": {a: 0.1, b: 0.0}}
    assert LO.estimate(ROWS, "night", zero)["fatalities"] == 1.0
    # a table with a cell nobody is in is complete for this flood
    extra = {"signed_off_by": "An Engineer", "rates": {a: 0.1, b: 0.02, ("medium", "15to60"): 0.3}}
    assert abs(LO.estimate(ROWS, "night", extra)["fatalities"] - 1.2) < 1e-9
    # no structure in the water: nothing to rate, the total is zero
    assert LO.estimate([], "night", full)["fatalities"] == 0.0
    # no table / unsigned table: not estimated, as before
    assert LO.estimate(ROWS, "night", None)["fatalities"] is None
    assert LO.estimate(ROWS, "night", {"rates": {"{}/{}".format(*a): 0.1}})["fatalities"] is None


if __name__ == "__main__":
    test_a_rate_table_missing_a_cell_gives_no_fatality_total()
    test_the_missing_cell_can_come_first_or_last()
    test_a_flooded_cell_with_nobody_in_it_still_needs_a_rate()
    test_a_complete_rate_table_still_gives_the_sum()
    print("ok test_loss_partial_rates")
