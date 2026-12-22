"""Unit tests for core/hecras_perim (the 2D-area perimeter corner chamfer, Runner 3.177.0).

Pure numpy + stdlib: no GDAL, no HEC-RAS. Run in the suite (python3 -m
nd_breach_runner.tests.run_tests) or directly (python3 -m nd_breach_runner.tests.test_hecras_perim).
"""
import numpy as np

from nd_breach_runner.core import hecras_perim as hp
from nd_breach_runner.tests.registry import test


def _ring_area(ring):
    r = np.asarray(ring, float).reshape(-1, 2)
    if len(r) > 1 and np.allclose(r[0], r[-1]):
        r = r[:-1]
    x, y = r[:, 0], r[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _spike_triangle():
    # one very acute vertex (idx 1, ~3.8 deg) between two ~88 deg vertices
    return np.array([[0.0, 0.0], [300.0, 10.0], [0.0, 20.0]])


# 1. A corner sharper than the threshold is blunted into two vertices that open the angle.
@test
def test_perim_chamfer_blunts_sharp_corner():
    ring = _spike_triangle()
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert len(info["candidates"]) == 1, info["candidates"]
    assert len(info["chamfered"]) == 1, info["chamfered"]
    assert info["sharpest_deg"] < 40.0
    assert len(new) == len(ring) + 1, "each chamfer adds one vertex"
    # the original sharp vertex is gone
    assert not np.any(np.all(np.isclose(new, ring[1]), axis=1)), "sharp vertex still present"
    # re-scanning the new ring: the sharpest corner has opened well past the old tip angle
    _, after = hp.chamfer_ring(new, min_deg=40.0, setback=40.0)
    assert after["sharpest_deg"] > info["sharpest_deg"] + 30.0, (info["sharpest_deg"],
                                                                  after["sharpest_deg"])


# 2. With no corner sharper than the threshold, the ring is returned unchanged (byte-identical).
@test
def test_perim_chamfer_noop_when_blunt():
    per = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]])  # all 90 deg
    new, info = hp.chamfer_ring(per, min_deg=40.0, setback=40.0)
    assert info["candidates"] == [] and info["chamfered"] == []
    assert np.array_equal(new, per), "a ring with no sharp corner must be unchanged"
    assert abs(info["sharpest_deg"] - 90.0) < 1e-6


# 3. A sharp corner near a protected feature (dam / breach) is left alone.
@test
def test_perim_chamfer_protects_dam_corner():
    ring = _spike_triangle()
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0,
                                protect_pts=[ring[1]], protect_tol=25.0)
    assert len(info["candidates"]) == 1
    assert info["chamfered"] == [], "a protected corner must not be blunted"
    assert len(info["left"]) == 1 and "dam or breach" in info["left"][0]["why"]
    assert np.array_equal(new, ring), "protected-only case leaves the ring unchanged"


# 4. Chamfering keeps the flooded footprint almost unchanged (only a small corner triangle goes).
@test
def test_perim_chamfer_preserves_footprint():
    ring = _spike_triangle()
    a0 = _ring_area(ring)
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    a1 = _ring_area(new)
    assert a1 <= a0, "chamfer only removes a sliver, never adds area"
    assert (a0 - a1) / a0 < 0.05, "footprint changed by more than 5 percent: {} -> {}".format(a0, a1)


# 5. The set-back is clamped so it never overshoots a short adjacent edge.
@test
def test_perim_chamfer_clamps_setback_on_short_edge():
    # a sharp vertex (idx 1) whose adjacent edges are short; setback 40 must clamp to 0.45*edge
    ring = np.array([[0.0, 0.0], [20.0, 1.0], [0.0, 2.0], [-40.0, 1.0]])
    la = float(np.hypot(*(ring[0] - ring[1])))   # edge idx1->idx0
    lc = float(np.hypot(*(ring[2] - ring[1])))   # edge idx1->idx2
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert len(info["chamfered"]) >= 1
    da, dc = info["chamfered"][0]["setback"]
    assert da < 40.0 and dc < 40.0, "setback not clamped below the request"
    assert da <= 0.45 * la + 0.01 and dc <= 0.45 * lc + 0.01, (da, dc, la, lc)


# 6. settings(): defaults, environment parsing, build-option override, and validation.
@test
def test_perim_chamfer_settings():
    s = hp.settings(environ={})
    assert s == {"mode": None, "deg": 40.0, "setback_ft": 40.0}
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on"})["mode"] is True
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "off"})["mode"] is False
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "auto"})["mode"] is None
    # build option wins over the environment
    assert hp.settings({"perim_chamfer": False},
                       environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on"})["mode"] is False
    # deg / ft from the environment
    s2 = hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER_DEG": "35",
                              "NDBREACH_HECRAS_PERIM_CHAMFER_FT": "25"})
    assert s2["deg"] == 35.0 and s2["setback_ft"] == 25.0
    for bad in ({"perim_chamfer": "maybe"}, {"perim_chamfer_deg": "100"},
                {"perim_chamfer_deg": "x"}):
        try:
            hp.settings(bad, environ={})
        except hp.PerimChamferError:
            pass
        else:
            raise AssertionError("expected PerimChamferError for {!r}".format(bad))


# 7. note(): describes what was blunted, and is None when the step did nothing.
@test
def test_perim_chamfer_note():
    _, info = hp.chamfer_ring(_spike_triangle(), min_deg=40.0, setback=40.0)
    n = hp.note(info, "ft")
    assert n and "blunted" in n and "face errors" in n
    _, empty = hp.chamfer_ring(
        np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]]), min_deg=40.0)
    assert hp.note(empty, "ft") is None


if __name__ == "__main__":
    import sys
    from nd_breach_runner.tests.registry import TESTS
    mine = [t for t in TESTS if t.__module__ == __name__]
    fails = 0
    for t in mine:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            fails += 1
            import traceback
            print("FAIL", t.__name__, "->", e)
            traceback.print_exc()
    print("\n{} passed, {} failed, of {}".format(len(mine) - fails, fails, len(mine)))
    sys.exit(1 if fails else 0)


# --- review fixes (PR #763 adversarial review) ------------------------------------------------
def _notch_ring(exterior_deg=25.0, ccw=True):
    """A 1000 x 600 rectangle with a narrow V notch cut into its top edge: the notch tip is a
    REFLEX vertex of the polygon whose exterior wedge (the notch opening) is `exterior_deg`."""
    half = np.tan(np.radians(exterior_deg / 2.0)) * 300.0
    ring = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 600.0], [500.0 + half, 600.0],
                     [500.0, 300.0], [500.0 - half, 600.0], [0.0, 600.0]])
    return ring if ccw else ring[::-1].copy()


@test
def test_perim_chamfer_leaves_a_sharp_reflex_notch_alone():
    for ccw in (True, False):
        ring = _notch_ring(25.0, ccw)
        angs = hp._ring_angles(ring)
        tip = int(np.argmin(np.hypot(ring[:, 0] - 500.0, ring[:, 1] - 300.0)))
        assert abs(angs[tip] - (360.0 - 25.0)) < 0.1, angs[tip]
        new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
        assert not info["chamfered"], info
        assert np.array_equal(new, ring), "the reflex notch tip was moved"
        assert abs(_ring_area(new) - _ring_area(ring)) < 1e-9


@test
def test_perim_chamfer_convex_spike_either_winding_still_shrinks():
    for ring in (_spike_triangle(), _spike_triangle()[::-1].copy()):
        new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
        assert len(info["chamfered"]) == 1
        assert _ring_area(new) < _ring_area(ring)


@test
def test_perim_chamfer_setback_zero_is_a_no_op():
    ring = _spike_triangle()
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=0.0)
    assert np.array_equal(new, ring) and not info["chamfered"]
    assert hp.settings({"perim_chamfer": "on", "perim_chamfer_ft": 0}, environ={})["mode"] is False


@test
def test_perim_chamfer_cut_that_would_cross_the_outline_is_kept():
    # a sharp convex corner with another vertex of the ring just inside its cut-off triangle
    ring = np.array([[0.0, 0.0], [300.0, 10.0], [0.0, 20.0], [0.0, 12.0], [290.0, 10.5],
                     [0.0, 8.0]])
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert all(c["xy"] != [300.0, 10.0] for c in info["chamfered"]), info
    assert _ring_area(new) <= _ring_area(ring) + 1e-9


@test
def test_perim_chamfer_bad_env_is_ignored_but_bad_option_raises():
    s, warn = hp.settings_for_export({}, environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "maybe"})
    assert s["mode"] is None and warn and "maybe" in warn
    s, warn = hp.settings_for_export({}, environ={"NDBREACH_HECRAS_PERIM_CHAMFER_FT": "x"})
    assert s["setback_ft"] == hp.SETBACK_FT and warn
    s, warn = hp.settings_for_export({"perim_chamfer": "on"},
                                     environ={"NDBREACH_HECRAS_PERIM_CHAMFER_DEG": "500"})
    assert s["mode"] is True and s["deg"] == hp.MIN_ANGLE_DEG and warn
    try:
        hp.settings_for_export({"perim_chamfer": "maybe"}, environ={})
    except hp.PerimChamferError:
        pass
    else:
        raise AssertionError("a bad build option must still raise")


# --- end to end on test_hecras_p0's synthetic run (GDAL; skips without it) ---------------------
def _e2e(fn):
    import os
    import shutil
    import tempfile
    from nd_breach_runner.tests import test_hecras_p0 as P
    if P._skip():
        return
    d = tempfile.mkdtemp()
    try:
        P._run(d)
        fn(d)
    finally:
        shutil.rmtree(d)


def _build(d, sub, options=None, environ=None):
    import os
    from nd_breach_runner.core import hecras_model as hm
    logs = []
    old = {k: os.environ.get(k) for k in (environ or {})}
    try:
        os.environ.update(environ or {})
        r = hm.build_model(d, out_folder=os.path.join(d, sub), options=options, log=logs.append)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return r, logs


@test
def test_hecras_export_cvt_failure_never_ships_a_chamfered_perimeter():
    """CVT asked for, the CVT-only chamfer moves corners, then the CVT layout raises: the export
    is rebuilt on the grid with the perimeter exactly as the plain grid export has it, and the
    notes say so. With the chamfer FORCED on, the cut perimeter stays and the note says how many
    corners moved."""
    from nd_breach_runner.core import boannmesh_cvt as cvt

    def body(d):
        base, logs = _build(d, "grid")
        per0 = np.asarray(base["model"].perimeter)
        assert any("HEC-RAS mesh layout: grid/gmsh (default)" in ln for ln in logs), logs[:5]
        real_ch, real_gen = hp.chamfer_ring, cvt.generate

        def eager(ring, **k):                   # blunt every convex corner of the test ring
            return real_ch(ring, **dict(k, min_deg=179.0))

        def boom(*a, **k):
            raise RuntimeError("structure setup failed")
        hp.chamfer_ring, cvt.generate = eager, boom
        try:
            r, logs = _build(d, "auto", options={"hecras_mesh": "cvt"})
            assert np.allclose(np.asarray(r["model"].perimeter), per0), \
                "a failed CVT export kept the chamfered perimeter"
            assert any("rebuilt on the regular grid" in n for n in r["notes"]), r["notes"]
            assert not any(n.startswith("Perimeter chamfer") for n in r["notes"]), r["notes"]
            r2, _ = _build(d, "forced", options={"hecras_mesh": "cvt", "perim_chamfer": "on"})
            assert len(r2["model"].perimeter) > len(per0)
            assert any("corner(s) of the 2D perimeter were moved" in n for n in r2["notes"]), \
                r2["notes"]
        finally:
            hp.chamfer_ring, cvt.generate = real_ch, real_gen
    _e2e(body)


@test
def test_hecras_export_survives_a_bad_chamfer_env_and_logs_the_mode():
    from nd_breach_runner.core import hecras_model as hm

    def body(d):
        base, _ = _build(d, "grid")
        r, logs = _build(d, "env", environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "maybe"})
        assert np.array_equal(np.asarray(r["model"].perimeter),
                              np.asarray(base["model"].perimeter))
        assert any("Ignored the perimeter chamfer environment" in n for n in r["notes"])
        assert any("HEC-RAS mesh layout: grid/gmsh" in ln for ln in logs)
        try:
            _build(d, "opt", options={"perim_chamfer": "maybe"})
        except hm.HecRasModelError:
            pass
        else:
            raise AssertionError("a bad perim_chamfer build option must stop the build")
    _e2e(body)


@test
def test_hecras_export_cvt_success_finishes():
    """The CVT path runs to the end (3.177.0 review: the CVT block shadowed the run's DamData)."""
    def body(d):
        r, logs = _build(d, "cvt", options={"hecras_mesh": "cvt"})
        assert any(n.startswith("Computation points from a CVT") for n in r["notes"]), r["notes"]
        assert any("HEC-RAS mesh layout: CVT (build option hecras_mesh)" in ln for ln in logs)
        import os
        rd = open(os.path.join(d, "cvt", "README_HECRAS.md"), encoding="utf-8").read()
        row = [ln for ln in rd.splitlines() if ln.startswith("| Computation points")]
        assert row and "from a CVT" in row[0] and "default" not in row[0], row
    _e2e(body)


@test
def test_perim_chamfer_closure_is_exact_at_projected_coordinates():
    # the last vertex is 40 units from the first: a real vertex, not a closing repeat
    ring = np.array([[620000.0, 5200000.0], [620300.0, 5200010.0], [620000.0, 5200020.0],
                     [619000.0, 5200020.0], [619000.0, 5199000.0], [620000.0, 5199960.0]])
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert info["chamfered"], info
    assert len(new) == len(ring) + len(info["chamfered"]), "a real end vertex was dropped"
    assert np.array_equal(new[-1], ring[-1])


# --- 3.182.0: fill narrow inward (reflex) perimeter notches -----------------------------------
def _needle_ring(mouth=40.0, depth=60.0, ccw=True):
    """A 1000 x 600 rectangle with a single-vertex inward needle cut into its top edge: the tip
    (500, 600 - depth) is a REFLEX vertex, `mouth` wide at the top edge."""
    h = mouth / 2.0
    ring = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 600.0], [500.0 + h, 600.0],
                     [500.0, 600.0 - depth], [500.0 - h, 600.0], [0.0, 600.0]])
    return ring if ccw else ring[::-1].copy()


@test
def test_fill_notch_drops_a_tight_reflex_needle_and_keeps_the_rest():
    for ccw in (True, False):
        ring = _needle_ring(mouth=40.0, depth=60.0, ccw=ccw)
        tip = int(np.argmin(np.hypot(ring[:, 0] - 500.0, ring[:, 1] - 540.0)))
        assert hp._ring_angles(ring)[tip] > 180.0, "the needle tip must be reflex"
        a0 = _ring_area(ring)
        new, info = hp.fill_sharp_notches(ring, cell=100.0)
        assert len(info["filled"]) == 1, info
        assert info["filled"][0]["xy"] == [500.0, 540.0], info["filled"][0]
        assert not any(np.allclose(q, [500.0, 540.0]) for q in new), "the needle tip survived"
        assert len(new) == len(ring) - 1
        assert _ring_area(new) > a0 and abs((_ring_area(new) - a0) - 1200.0) < 1.0, \
            "filling the needle should add its ~1200 sliver"
        # every other vertex is kept
        for v in ring:
            if not np.allclose(v, [500.0, 540.0]):
                assert any(np.allclose(v, q) for q in new), v
        # idempotent: a second pass fills nothing
        again, info2 = hp.fill_sharp_notches(new, cell=100.0)
        assert not info2["filled"] and np.array_equal(again, new)


@test
def test_fill_notch_leaves_a_wide_mouth_notch_alone():
    # same tip but the mouth is 400 (> 1.5 * cell): a real inlet, not a sub-cell needle
    ring = _needle_ring(mouth=400.0, depth=60.0)
    new, info = hp.fill_sharp_notches(ring, cell=100.0)
    assert not info["filled"], info
    assert np.array_equal(new, ring)


@test
def test_fill_notch_leaves_a_deep_large_area_notch_alone():
    # narrow mouth (40) but very deep (500): the fill triangle (~10000) exceeds 1.5 * cell^2
    ring = _needle_ring(mouth=40.0, depth=500.0)
    new, info = hp.fill_sharp_notches(ring, cell=70.0)
    assert not info["filled"], info
    assert np.array_equal(new, ring)


@test
def test_fill_notch_never_touches_a_convex_spike():
    # despike_ring owns convex needles; fill_sharp_notches must ignore them
    new, info = hp.fill_sharp_notches(_spike_triangle(), cell=100.0)
    assert not info["filled"] and np.array_equal(new, _spike_triangle())


@test
def test_fill_notch_protects_the_dam_or_breach():
    ring = _needle_ring(mouth=40.0, depth=60.0)
    new, info = hp.fill_sharp_notches(ring, cell=100.0, protect_pts=[[500.0, 540.0]],
                                      protect_tol=50.0)
    assert not info["filled"], info
    assert len(info["left"]) == 1 and "dam or breach" in info["left"][0]["why"]
    assert np.array_equal(new, ring)


@test
def test_fill_notch_note_mentions_face_errors_or_is_none():
    _, info = hp.fill_sharp_notches(_needle_ring(), cell=100.0)
    n = hp.notch_note(info, "ft")
    assert n and "face errors" in n and "notch" in n
    _, empty = hp.fill_sharp_notches(_needle_ring(mouth=400.0), cell=100.0)
    assert hp.notch_note(empty, "ft") is None


# --- 3.184.0: interior_angles strips the closing repeat EXACTLY (np.array_equal), so routing
# fill_sharp_notches through the public wrapper cannot drop a real vertex and desync its loop ---
def _short_closing_edge_ring():
    """An OPEN ring whose two ends are one short edge apart at a UTM-northing-scale coordinate
    (~5,200,000): np.allclose (rtol 1e-5 -> ~52 units there) would merge them, but they are two
    distinct real vertices. This is the case hecras_model.despike_ring / chamfer_ring use
    np.array_equal to avoid."""
    return np.array([[5200000.0, 300000.0], [5200000.0, 300600.0], [5200600.0, 300600.0],
                     [5200600.0, 300000.0], [5200030.0, 300000.0]])


@test
def test_interior_angles_keeps_a_short_closing_edge_vertex():
    r = _short_closing_edge_ring()
    assert np.allclose(r[0], r[-1]), "sanity: np.allclose WOULD merge these ends"
    assert not np.array_equal(r[0], r[-1]), "sanity: they are distinct vertices"
    angs = hp.interior_angles(r)
    assert len(angs) == len(r), "interior_angles dropped a real vertex (allclose, not array_equal)"
    # an EXACT closing repeat is still dropped, as before
    closed = np.vstack([r, r[0]])
    assert len(hp.interior_angles(closed)) == len(r), "an exact closing repeat must still be dropped"


@test
def test_fill_notch_no_indexerror_on_short_closing_edge():
    # regression: with the inner measure as np.allclose-based interior_angles, this ring made the
    # per-pass angle array one short of the ring and the loop raised IndexError mid-export
    closed = np.vstack([_short_closing_edge_ring(), _short_closing_edge_ring()[0]])
    new, info = hp.fill_sharp_notches(closed, cell=100.0)   # must not raise
    assert len(new) >= 4 and not info["filled"], info
