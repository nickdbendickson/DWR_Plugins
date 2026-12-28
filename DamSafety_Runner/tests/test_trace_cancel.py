"""3.191.1–3.195.1: Cancel during priority_flood / trace_downstream and remaining hot paths."""
from unittest.mock import MagicMock, patch

import numpy as np

from nd_breach_runner.core import impacts, stoprule, workflow
from nd_breach_runner.core import anuga_model as anuga_model
from nd_breach_runner.core import terrain
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.lisflood import Cancelled
from nd_breach_runner.tests.registry import test as register


@register
def priority_flood_honours_cancel():
    """A cancel mid-fill raises Cancelled and does not finish the heap."""
    # Large enough that the fill runs past the second cancel poll (_CANCEL_EVERY).
    z = np.full((200, 200), 10.0)
    z[20:180, 20:180] = 5.0
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2          # first poll continues; second aborts

    try:
        terrain.priority_flood(z, cancel=cancel)
    except Cancelled:
        assert calls["n"] >= 2
        return
    raise AssertionError("priority_flood ignored cancel")


@register
def priority_flood_without_cancel_still_fills():
    z = np.full((20, 20), 10.0)
    z[5:15, 5:15] = 5.0
    f = terrain.priority_flood(z)
    assert f[10, 10] >= 10.0 - 1e-9


@register
def trace_downstream_honours_cancel_before_walk():
    """Cancel that trips during the fill aborts before a path is returned."""
    from nd_breach_runner.core.grid import Grid

    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    # Cancel on the first poll inside priority_flood.
    try:
        terrain.trace_downstream(g, (5.0, 200.0), 500.0, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("trace_downstream ignored cancel")


@register
def downstream_trace_propagates_cancel():
    """Bare except in _downstream_trace must not swallow Cancelled."""
    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    try:
        terrain._downstream_trace(g, (5.0, 200.0), 500.0, None, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("_downstream_trace swallowed cancel")


@register
def stoprule_flow_path_honours_cancel():
    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    try:
        stoprule.flow_path(g, (5.0, 200.0), cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("stoprule.flow_path ignored cancel")


@register
def edge_decisions_propagates_cancel():
    z = np.linspace(0.0, 10.0, 20).reshape(1, -1).repeat(20, axis=0)
    g = Grid(z, 0.0, 200.0, 10.0)
    depth = np.zeros_like(z)
    depth[:, -1] = 5.0
    rec = impacts.Receptors()
    rec.add_points([(150.0, 100.0)], ids=["s1"])
    src = MagicMock()
    src.read.return_value = g
    with patch.object(impacts.terrain, "trace_downstream", side_effect=Cancelled("cancelled")):
        try:
            impacts.edge_decisions(rec, src, g, depth, ["E"], 0.1, 1000.0, cancel=lambda: False)
        except Cancelled:
            return
    raise AssertionError("edge_decisions swallowed cancel")


@register
def gmsh_spec_propagates_cancel():
    z = np.ones((12, 12), float) * 5.0
    g = Grid(z, 0.0, 120.0, 10.0)
    outer = [[0.0, 0.0], [120.0, 0.0], [120.0, 120.0], [0.0, 120.0]]
    st = type("St", (), {"threads": 0, "gmsh": {}})()
    inlet = [[40.0, 60.0], [80.0, 60.0]]
    try:
        anuga_model.gmsh_spec(g, outer, (60.0, 60.0), inlet, [], [], st, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("gmsh_spec swallowed cancel")


@register
def flip_blocked_honours_cancel():
    z = np.full((40, 40), 10.0)
    z[8:32, 8:32] = 5.0
    pg = Grid(z, 0.0, 400.0, 10.0)
    try:
        workflow._flip_blocked(pg, None, terrain.SIDE_LOWER, None, (0.0, 0.0), (100.0, 100.0),
                               8.0, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("_flip_blocked ignored cancel")


@register
def inflow_water_check_does_not_swallow_cancel():
    """_inflow_water_check's broad except around _flip_blocked must re-raise Cancelled."""
    import inspect
    src = inspect.getsource(workflow._inflow_water_check)
    i = src.index("_flip_blocked(")
    tail = src[i:i + 400]
    assert "except lfmod.Cancelled" in tail and tail.index("except lfmod.Cancelled") < \
        tail.index("except Exception"), tail
