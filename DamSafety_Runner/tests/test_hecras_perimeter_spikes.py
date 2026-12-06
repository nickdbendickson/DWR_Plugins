"""3.134.0: HEC-RAS 6.6 stops mesh generation with "Arithmetic operation resulted in an
overflow" on a needle-sharp 2D-area corner (Absaraka export, one 11.3 degree spike).
thin_ring now cuts corners sharper than PERIM_MIN_ANGLE_DEG off the perimeter."""
import numpy as np

from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.tests.registry import test


def _angles(r):
    r = np.asarray(r, float)
    a = np.roll(r, 1, 0) - r
    b = np.roll(r, -1, 0) - r
    c = (a * b).sum(1) / (np.hypot(*a.T) * np.hypot(*b.T))
    return np.degrees(np.arccos(np.clip(c, -1, 1)))


@test
def hecras_perimeter_spike_is_cut():
    # the Absaraka shape: 390 ft in, 544 ft out, 11.3 degrees at the tip
    tip = np.array([1000.0, 0.0])
    d1 = np.array([np.cos(np.radians(95.0)), np.sin(np.radians(95.0))])
    d2 = np.array([np.cos(np.radians(95.0 - 11.3)), np.sin(np.radians(95.0 - 11.3))])
    ring = np.array([(0, -500), (2000, -500), (2000, 1500), tuple(tip + 544 * d2), tuple(tip),
                     tuple(tip + 390 * d1), (0, 1500)], float)
    assert _angles(ring).min() < 12
    out = hm.thin_ring(ring, 100.0)
    assert len(out) < len(ring)
    assert not any(np.allclose(q, tip) for q in out)
    assert _angles(out).min() >= hm.PERIM_MIN_ANGLE_DEG


@test
def hecras_perimeter_spike_kept_vertex_stays():
    ring = np.array([(0, 0), (1000, 0), (1000, 1000), (520, 1000), (500, 100), (480, 1000),
                     (0, 1000)], float)
    assert hm.despike_ring(ring) == [0, 1, 2, 3, 5, 6]
    assert hm.despike_ring(ring, keep=[4]) == list(range(7))
    out = hm.thin_ring(ring, 10.0, keep=[4])
    assert any(np.allclose(q, (500, 100)) for q in out)


@test
def hecras_perimeter_without_spikes_unchanged():
    sq = np.array([(0, 0), (1000, 0), (1000, 1000), (0, 1000)], float)
    assert np.array_equal(hm.thin_ring(sq, 10.0), sq)
    tri = np.array([(0, 0), (1000, 0), (500, 100)], float)   # 3 vertices stay, however sharp
    assert len(hm.thin_ring(tri, 10.0)) == 3


@test
def hecras_perimeter_sharp_corner_left_behind_a_cut_spike_goes_too():
    # the 10 degree tip at (480, 100) is cut; the 33 degree corner it leaves at (560, 500)
    # goes too (Absaraka: "1 face errors detected on the perimeter of the mesh" until it
    # did), the box corners stay
    ring = np.array([(0, 0), (1000, 0), (1000, 1000), (800, 1000), (560, 500), (480, 100),
                     (500, 1000), (0, 1000)], float)
    assert hm.despike_ring(ring) == [0, 1, 2, 3, 6, 7]
    assert hm.despike_ring(ring, neighbour_deg=0.0) == [0, 1, 2, 3, 4, 6, 7]
    # a spike's blunt neighbour stays
    ring2 = np.array([(0, 0), (1000, 0), (1000, 1000), (520, 1000), (500, 100), (480, 1000),
                      (0, 1000)], float)
    assert hm.despike_ring(ring2) == [0, 1, 2, 3, 5, 6]
