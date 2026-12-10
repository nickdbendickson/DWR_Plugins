"""S7 (Runner 3.22.x): crossings still blocked after the DEM cuts.

A bare-earth road or rail embankment is a wall across the channel until a culvert, bridge or
notch is cut through it. The cut can be too narrow for the model cell (a 1.2 m guessed box in a
30 m cell cuts nothing), or there may be no structure at all, and the wall then survives into
the model DEM. structures.crossing_barriers walks the flow path on the model DEM AFTER the cuts,
takes the running minimum of the bed (conditioning.ChannelBurn's enforced-fall pattern), and
reports where the bed still rises above the lowest ground already reached, within max(1 cell,
60 m) of a road, rail or STRUCTURES line. Report only: it cuts nothing and changes no number."""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from nd_breach_runner.core import structures as S  # noqa: E402
from nd_breach_runner.core.grid import Grid  # noqa: E402
from nd_breach_runner.tests.registry import test  # noqa: E402


def _crossing(resid, cell=10.0, nx=24, ny=12, bed_row=6, emb_col=10, emb_cells=3):
    """A model DEM with a flat channel approach (bed 100 m) meeting a road embankment whose
    crown, after the cut, sits `resid` m above the approach, then drops to 99 m downstream. The
    flow path is the channel-row centreline (upstream to downstream); the road is a line across
    the channel at the embankment. Returns (grid, trace, road_line, crown_x, channel_y)."""
    z = np.full((ny, nx), 108.0)                       # floodplain
    row = np.full(nx, 100.0)                           # flat approach bed
    row[emb_col:emb_col + emb_cells] = 100.0 + resid   # residual embankment crown after the cut
    row[emb_col + emb_cells:] = 99.0                   # downstream, lower
    z[bed_row, :] = row
    g = Grid(z.astype(float), 0.0, ny * cell, cell)    # y0 is the top edge
    yc = float(g.y_centers()[bed_row])
    xc = g.x_centers()
    trace = np.column_stack([xc, np.full(nx, yc)])     # along the channel row, upstream first
    crown_x = float(xc[emb_col + emb_cells // 2])
    road = np.array([[crown_x, yc - 40.0], [crown_x, yc + 40.0]])   # crosses the channel
    return g, trace, road, crown_x, yc


@test
def crossing_barriers_flags_an_embankment_still_walling_the_channel():
    g, trace, road, crown_x, _ = _crossing(resid=1.07)
    cc = S.crossing_barriers(g, trace, [road], cell=10.0)
    assert cc is not None, "expected a crossing check result"
    assert cc["blocked"] == 1, cc
    assert abs(cc["worst_height_m"] - 1.07) < 0.05, cc
    b = cc["barriers"][0]
    assert abs(b["x"] - crown_x) <= 15.0, b
    assert b["height_m"] >= cc["tol_m"], b


@test
def crossing_barriers_passes_a_crossing_the_cut_opened():
    # the cut brought the crown down to the channel bed: no residual wall
    g, trace, road, _, _ = _crossing(resid=0.0)
    cc = S.crossing_barriers(g, trace, [road], cell=10.0)
    assert cc is not None and cc["blocked"] == 0, cc
    assert cc["worst_height_m"] == 0.0, cc


@test
def crossing_barriers_ignores_a_rise_far_from_any_crossing_line():
    # the embankment is there, but the only line is 500 m off the channel, so it is not a
    # road / rail / STRUCTURES crossing and must not be flagged
    g, trace, _, crown_x, yc = _crossing(resid=1.07)
    far = np.array([[crown_x, yc + 500.0], [crown_x + 10.0, yc + 500.0]])
    cc = S.crossing_barriers(g, trace, [far], cell=10.0)
    assert cc is not None and cc["blocked"] == 0, cc


@test
def crossing_barriers_returns_none_without_lines_or_a_trace():
    g, trace, road, _, _ = _crossing(resid=1.07)
    assert S.crossing_barriers(g, trace, [], cell=10.0) is None
    assert S.crossing_barriers(g, trace[:1], [road], cell=10.0) is None


@test
def crossing_barriers_local_pass_finds_a_cut_beside_the_trace():
    # 3.157.0 (Absaraka ND00199): the 30 m planning trace crosses the road one row beside the
    # culvert cut. The embankment on the trace row stands 1.5 m, but the cut on the channel row
    # is open, so the local minimax pass says the crossing is open.
    g, trace, road, crown_x, yc = _crossing(resid=0.0)
    z = g.data.copy()
    z[5, :] = z[6, :]
    z[5, 10:13] = 101.5                       # the embankment beside the cut, on the trace row
    g2 = Grid(z, g.x0, g.y0, g.dx)
    tr = np.column_stack([g2.x_centers(), np.full(g2.nx, float(g2.y_centers()[5]))])
    old = S.crossing_barriers(g2, tr, [road], cell=10.0, local_pass=False)
    new = S.crossing_barriers(g2, tr, [road], cell=10.0)
    assert old["blocked"] == 1, old
    assert new["blocked"] == 0, new


@test
def crossing_barriers_lists_a_linked_culvert_apart():
    g, trace, road, crown_x, yc = _crossing(resid=1.07)
    link = np.array([[crown_x - 15.0, yc], [crown_x + 15.0, yc]])
    cc = S.crossing_barriers(g, trace, [road], cell=10.0, open_lines=[link])
    assert cc["blocked"] == 0 and cc["linked"] == 1, cc


def _cut_face_connected(cell, ang_deg, ox, oy):
    """A road embankment (3 cells wide, 3 m high) across the domain at angle ang; a 3.2-cell
    culvert line along the flow direction (normal to the road) through (ox, oy), inverts at the
    bed. Returns whether the cut cells join the two sides of the road through cell FACES."""
    from collections import deque
    from nd_breach_runner.core import conditioning as cond
    nx, ny = 24, 16
    X, Y = np.meshgrid((np.arange(nx) + 0.5) * cell, (ny - np.arange(ny) - 0.5) * cell)
    a = np.radians(ang_deg)
    side = (X - ox) * np.cos(a) + (Y - oy) * np.sin(a)
    g = Grid(100.0 + np.where(np.abs(side) <= 1.5 * cell, 3.0, 0.0), 0.0, ny * cell, cell)
    u = np.array([np.cos(a), np.sin(a)])
    c = np.array([ox, oy])
    s = S.Structure("culvert", np.array([c - 1.6 * cell * u, c + 1.6 * cell * u]), 1.2, 0.9,
                    invert_up_m=100.0, invert_dn_m=100.0)
    cut, _, _ = cond.Edits(notches=[s.notch(cell)]).apply(g)
    low = (g.data - cut.data) > 0.5
    # start on the upstream side of the road: cut cells, or cells already at the bed
    up = low | ((side < -1.5 * cell) & (g.data <= 100.0 + 1e-9))
    q = deque(zip(*np.nonzero(up & (side < -0.5 * cell))))
    seen = set(q)
    while q:
        r, cc = q.popleft()
        if side[r, cc] > 0.5 * cell and (low[r, cc] or g.data[r, cc] <= 100.0 + 1e-9):
            return True
        for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            p = (r + dr, cc + dc)
            if 0 <= p[0] < ny and 0 <= p[1] < nx and p not in seen and \
                    (low[p] or (abs(side[p]) > 1.5 * cell and g.data[p] <= 100.0 + 1e-9)):
                seen.add(p)
                q.append(p)
    return False


@test
def structure_cut_corridor_is_face_connected_at_any_angle():
    # 3.157.0 (Absaraka ND00199, guess 148TH AVE SE): with a one-cell corridor, a cut along a line
    # that is skew to the grid (or runs along a cell edge) can be a staircase of cells touching
    # only at corners, which the engines see as shut. The corridor is now at least sqrt(2) cells
    # wide beside the line. A one-cell corridor (3.156.0) leaves 30 of these 84 cases not face-connected; with the wider corridor none.
    bad = []
    for cell in (10.0, 30.0):
        k = cell / 10.0
        for ang in (0, 15, 30, 45, 60, 75, 90):
            for ox in (120.0 * k, 125.0 * k):
                for oy in (80.0 * k, 83.0 * k, 85.0 * k):
                    if not _cut_face_connected(cell, ang, ox, oy):
                        bad.append((cell, ang, ox, oy))
    assert not bad, bad


@test
def structures_layer_guess_is_labelled_not_surveyed():
    line = np.array([[0.0, 0.0], [30.0, 0.0]])
    g = S.label_source(S.Structure("culvert", line, name="guess: 148TH AVE SE"), {})
    assert g.source == "guess" and g.surveyed is False
    m = S.label_source(S.Structure("culvert", line, name="NBI 9117181 (matched guess: 30TH ST SE)"),
                       {})
    assert m.source == "inventory" and m.surveyed is True
    o = S.label_source(S.Structure("culvert", line, name="OSM way/1 culvert"), {"source": "OSM"})
    assert o.surveyed is False
