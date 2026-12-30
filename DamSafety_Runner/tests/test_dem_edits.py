"""S3: the DEM-edits record. model_dem keeps the structure-cut counts it used to discard, and
the engine-DEM-minus-source footprint covers the UNION of the per-edit masks (overlapping cuts
are counted once), not the SUM of the per-cut counts."""
import numpy as np

from nd_breach_runner.tests.registry import test as register
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core import conditioning as cond
from nd_breach_runner.core import structures as structmod
from nd_breach_runner.core.structures import KIND_NOTCH
from nd_breach_runner.core import workflow


class _FlatRidge:
    """A flat embankment at 560 m; read() ignores the bounds and returns the same grid."""
    z_to_m = 1.0

    def __init__(self, n=40, cell=1.0, z=560.0):
        self.base = np.full((n, n), float(z))
        self.cell = cell
        self.n = n

    def read(self, bounds, cell):
        return Grid(self.base.copy(), 0.0, self.n * self.cell, cell)


def _changed_mask(notch, src_grid):
    """Cells one notch lowers when applied on its own to a fresh source grid."""
    before = src_grid.masked()
    z = before.copy()
    init = np.zeros_like(z)
    notch.apply(src_grid, z, init)
    with np.errstate(invalid="ignore"):
        return np.isfinite(z) & np.isfinite(before) & (z != before)


@register
def dem_edits_footprint_is_union_not_sum_of_cut_counts():
    terr = _FlatRidge()
    cell = terr.cell
    line = np.array([[5.0, 20.0], [35.0, 20.0]])
    # two cuts on the same corridor; the second is deeper, so it re-cuts the same cells
    s1 = structmod.Structure(kind=KIND_NOTCH, line=line, width_m=3.0,
                             invert_up_m=550.0, invert_dn_m=550.0, name="n1")
    s2 = structmod.Structure(kind=KIND_NOTCH, line=line, width_m=3.0,
                             invert_up_m=540.0, invert_dn_m=540.0, name="n2")

    info = {}
    g = workflow.model_dem(terr, [s1, s2], "lisflood", (0.0, 0.0, 40.0, 40.0), cell,
                           edits_out=info)

    # the counts model_dem used to discard are kept, one per cut, all > 0
    counts = info["counts"]
    assert set(counts) == {"notches:n1", "notches:n2"}, counts
    assert all(v > 0 for v in counts.values()), counts

    # the edits footprint = where the engine DEM differs from the plain source DEM
    model, source = info["model"], info["source"]
    with np.errstate(invalid="ignore"):
        footprint = model.valid() & source.valid() & (model.data != source.data)

    # the union of the per-cut masks, each cut applied on its own to the plain source
    union = (_changed_mask(s1.notch(cell), terr.read(None, cell))
             | _changed_mask(s2.notch(cell), terr.read(None, cell)))

    # the overlap is real: the summed counts double-count the shared cells
    assert sum(counts.values()) > int(union.sum()), (counts, int(union.sum()))
    # the footprint matches the UNION, not the SUM
    assert np.array_equal(footprint, union)
    assert int(footprint.sum()) == int(union.sum())
    # model_dem returned exactly the grid it recorded as the model
    assert g is model

    # no structures -> no edits recorded and no footprint
    none = {}
    workflow.model_dem(terr, [], "lisflood", (0.0, 0.0, 40.0, 40.0), cell, edits_out=none)
    assert none["counts"] == {}
    with np.errstate(invalid="ignore"):
        empty = none["model"].valid() & none["source"].valid() & \
            (none["model"].data != none["source"].data)
    assert not empty.any()


def _cut(z, cell, line, width, **kw):
    """(lowered cells, the cut grid) for one notch on the array z."""
    g = Grid(np.asarray(z, float).copy(), 0.0, z.shape[0] * cell, cell)
    out, _, _ = cond.Edits(notches=[cond.Notch(np.array(line, float), width, **kw)]).apply(g)
    return out.data < z - 1e-9, out.data


@register
def a_wide_bridge_cut_stops_at_the_ends_of_its_line():
    # Raleigh DWR-2710: a 146 m wide cut on a 32 m line dug a near circle, 73 m past each end
    cell, n = 4.0, 80
    z = np.full((n, n), 510.0)
    z[:, 38:42] = 501.0                        # the river, along the line
    x = 160.0
    lowered, _ = _cut(z, cell, [[x, 176.0], [x, 144.0]], 146.0)
    rows, cols = np.nonzero(lowered)
    y = (n - rows - 0.5) * cell
    assert y.max() <= 176.0 + cell and y.min() >= 144.0 - cell, (y.min(), y.max())
    # still the bridge's full width beside the line, less the river
    assert abs((np.ptp(cols) + 1) * cell - 146.0) <= 2 * cell, np.ptp(cols)
    assert lowered.sum() * cell ** 2 < 1.2 * 146.0 * 32.0


@register
def a_wide_bridge_cut_inside_its_embankment_still_joins_the_channel():
    # the line ends inside the fill, and the channel lies past it and off to one side
    cell, n = 4.0, 80
    z = np.full((n, n), 510.0)
    z[:26, 50:53] = 501.0                      # upstream channel, 24 m north of the line's end
    z[54:, 50:53] = 500.0                      # downstream channel
    lowered, out = _cut(z, cell, [[160.0, 176.0], [160.0, 144.0]], 146.0)
    low = out <= 501.0 + 1e-6
    start = np.zeros_like(low)
    start[0, 51] = True
    assert cond._joined(low, start)[n - 1, 51], "the cut must join the two channels"
    assert lowered.sum() * cell ** 2 < 1.4 * 146.0 * 32.0


@register
def a_cut_two_cells_wide_or_less_is_as_before():
    cell, n = 4.0, 60
    rng = np.random.RandomState(3)
    z = 510.0 + rng.rand(n, n)
    for ang in (0.0, 0.4, 1.1):
        u = np.array([np.cos(ang), np.sin(ang)]) * 15.0
        line = [np.array([120.0, 120.0]) - u, np.array([120.0, 120.0]) + u]
        for width in (3.0, 8.0):
            new = _cut(z, cell, line, width, min_half_cells=0.725)[1]
            old = _cut(z, cell, line, width, min_half_cells=0.725, end_cells=1e9)[1]
            assert np.array_equal(new, old), (ang, width)
