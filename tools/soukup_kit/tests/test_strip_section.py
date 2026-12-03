#!/usr/bin/env python3
"""Strip-deck channel section: the written DEM against the analytic design section (section_check),
the inflow width, and the round 1-4 ("point") decks reproduced exactly. Builds short decks only
(valley 3 km, plain 3 km); runs no flood model. numpy only (no GDAL, no pytest): runs in fast-checks."""
import contextlib
import filecmp
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KIT)
import make_decks as md  # noqa: E402
import section_check as sc  # noqa: E402

STAGES = np.round(np.arange(0.3, 1.3001, 0.05), 3)     # 0.3-1.3 m: the Soukup strip flood depths
# |panel conveyance error| allowed over STAGES. One flat elevation per cell cannot follow a 20 % bank
# that rises 0.2 dx per cell, so the residual grows with dx: 2 m and 4 m resolve the wedge, 6-16 m
# get one or two fitted bank rows (10 m only one: 1.3 %), 20 m has a single bank row that is mostly dry.
# For scale, 1 % conveyance moved the mile-14 arrival about 0.026 h in the Dec 3 aligned-8 m study
# (+2.3 % / -1.5 % decks were 0.10 h apart).
TOL = {2: 0.25, 4: 0.75, 6: 0.75, 8: 1.25, 10: 1.5, 16: 1.25, 20: 2.0}


class Base(unittest.TestCase):
    def setUp(self):
        for name, val in (("L_VALLEY", 3000.0), ("L_TOTAL", 6000.0)):
            p = mock.patch.object(md, name, val)
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    @staticmethod
    def lines(path):
        with open(path) as f:
            return [ln.strip() for ln in f]

    def build(self, dx, mode, kind="strip"):
        folder = os.path.join(self.tmp, "%s_%s_dx%g" % (kind, mode, dx))
        meta = md.write_deck(folder, md.frame(kind, 0.0, dx, mode), 1.0, strip_section=mode)
        z, _ = sc.read_asc(os.path.join(folder, "run.dem.asc"))
        return folder, meta, z

    @staticmethod
    def k_err(z, meta, s0):
        rows = sc.compare(z, meta, (s0,), STAGES)
        return np.array([r["k_panel_err_pct"] for r in rows]), np.array([r["area_err_pct"] for r in rows])


class Section(Base):
    def test_design_section_matches_numeric_integral(self):
        d = sc.design_section(STAGES)
        u = np.arange(-399.995, 400.0, 0.01)
        got = sc.measure_section(md.bank_profile(np.abs(u)), 0.01, STAGES)
        self.assertTrue(np.allclose(got["area"], d["area"], rtol=2e-4))
        self.assertTrue(np.allclose(got["k_panel"], d["k_panel"], rtol=2e-4))
        self.assertTrue(np.allclose(got["width"], d["width"], atol=0.02))

    def test_bank_mean_is_exact(self):
        lo, hi = np.array([96.0, 100.0, 104.0, -112.0]), np.array([104.0, 108.0, 112.0, -96.0])
        num = [md.bank_profile(np.abs(np.linspace(a, b, 200001))).mean() for a, b in zip(lo, hi)]
        self.assertTrue(np.allclose(md.bank_mean(lo, hi), num, atol=1e-5))

    def test_fit_section_matches_design(self):
        for dx in sorted(TOL):
            with self.subTest(dx=dx):
                _, meta, z = self.build(dx, "fit")
                for s0 in (1500.0, 4500.0):                  # valley (1 %) and plain (0.25 %)
                    ek, ea = self.k_err(z, meta, s0)
                    self.assertLessEqual(np.abs(ek).max(), TOL[dx], (dx, s0, ek))
                    self.assertLessEqual(np.abs(ea).max(), TOL[dx] + 0.5, (dx, s0, ea))
                # never worse than the round 1-4 point sampling at the peak stage (0.85 m)
                _, mp, zp = self.build(dx, "point")
                i = list(STAGES).index(0.85)
                self.assertLessEqual(abs(self.k_err(z, meta, 4500.0)[0][i]),
                                     abs(self.k_err(zp, mp, 4500.0)[0][i]) + 0.05)
                both = self.k_err(z, meta, 1500.0)[0].tolist() + self.k_err(z, meta, 4500.0)[0].tolist()
                self.assertAlmostEqual(meta["section_check"]["worst_k_panel_err_pct"],
                                       max(both, key=abs), delta=0.6)

    def test_old_8m_deck_is_flagged_by_the_cli(self):
        fit, _, _ = self.build(8, "fit")
        old, _, _ = self.build(8, "point")
        for folder, want in ((fit, 0), (old, 1)):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["section_check.py", folder, "--tol", "1.25"]), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(sc.main(), want)
        self.assertIn("over tol", out.getvalue())


class Inflow(Base):
    def test_inflow_spans_exactly_the_design_width(self):
        for dx in (2, 4, 6, 8, 10, 16, 20):
            with self.subTest(dx=dx):
                folder, meta, z = self.build(dx, "fit")
                self.assertAlmostEqual(meta["inflow_width_m"], 200.0, places=6)
                pts = [ln.split() for ln in self.lines(os.path.join(folder, "run.bci"))]
                series, i = {}, 1
                lines = self.lines(os.path.join(folder, "run.bdy"))
                while i < len(lines):
                    name, n = lines[i], int(lines[i + 1].split()[0])
                    series[name] = np.array([float(v.split()[0]) for v in lines[i + 2:i + 2 + n]])
                    i += 2 + n
                t, q = md.hydrograph()
                total = sum(series[p[4]] * dx for p in pts)      # QVAR is per unit width
                self.assertTrue(np.allclose(total, q, rtol=2e-3, atol=2e-3))
                # symmetric about the axis: the same weights on both sides
                ys = sorted(float(p[2]) for p in pts if float(p[1]) == float(pts[0][1]))
                axis = -meta["y0"]
                self.assertTrue(np.allclose(sorted(y - axis for y in ys), sorted(axis - y for y in ys)))

    def test_fit_rows_are_symmetric(self):
        for dx in (6, 8, 16):
            with self.subTest(dx=dx):
                _, meta, z = self.build(dx, "fit")
                col = z[:, len(z[0]) // 2]
                n = meta["y0"] + (meta["nrows"] - np.arange(meta["nrows"]) - 0.5) * dx
                for i in np.where(np.abs(n) < 140)[0]:
                    j = int(np.argmin(np.abs(n + n[i])))
                    self.assertLess(abs(n[j] + n[i]), 1e-9)
                    self.assertAlmostEqual(col[i], col[j], places=6)


class OldDecks(Base):
    def test_frame_kept_where_edges_already_fall_on_cell_edges(self):
        for dx in (2, 4, 10, 20):
            self.assertEqual(md.frame("strip", 0.0, dx, "fit"), md.frame("strip", 0.0, dx, "point"))

    def test_point_mode_is_the_round4_builder(self):
        for dx in (4, 8):
            with self.subTest(dx=dx):
                folder, meta, z = self.build(dx, "point")
                s, n = md.sn_grid(md.frame("strip", 0.0, dx, "point"))
                self.assertTrue(np.array_equal(z, np.round(md.bed(s, n, "strip"), 3)))
                want = int(((s >= 100) & (s < 100 + max(dx, 4.0)) & (np.abs(n) < md.HALF_CH)).sum())
                self.assertEqual(meta["inflow_cells"], want)
                self.assertNotIn("strip_section", meta)
                self.assertEqual(self.lines(os.path.join(folder, "run.bdy"))[1], "breach")

    def test_point_mode_at_8m_shows_the_old_208m_channel(self):
        _, meta, z = self.build(8, "point")
        got = sc.measure_section(z[:, 300], 8.0, [0.05])
        self.assertAlmostEqual(got["width"][0], 208.0)
        self.assertEqual(meta["inflow_cells"] * 8, 192)

    def test_other_kinds_are_unchanged(self):
        a, _, _ = self.build(20, "fit", "valley")
        b, _, _ = self.build(20, "point", "valley")
        for f in ("run.dem.asc", "run.bci", "run.bdy", "run.par", "deck.json"):
            self.assertTrue(filecmp.cmp(os.path.join(a, f), os.path.join(b, f), shallow=False), f)


if __name__ == "__main__":
    unittest.main(verbosity=2)
