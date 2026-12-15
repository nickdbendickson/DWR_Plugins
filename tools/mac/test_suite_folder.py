#!/usr/bin/env python3
"""The Mac suite folder is ~/damit-dam-suite (it was ~/dwr-dam-suite). Hermetic tests, no QGIS and no Mac.

Every case runs against a throw-away $HOME:
  * the installer's migration block (the lines between "# >>> suite folder" and "# <<< suite folder"
    in install_dwr_suite_mac.sh), run in bash in install and --check mode;
  * the "use ~/dwr-dam-suite until the installer has moved it" rule copied into the tools/mac shell
    scripts, nickreview_mac.suite_home() and the search lists of check_fv_tiles / check_terrain_breach;
  * the installer's Python step that decides ndsuite/dams_folder (run against a stand-in QSettings).

    python3 tools/mac/test_suite_folder.py -v
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.join(HERE, "install_dwr_suite_mac.sh")
BASH = shutil.which("bash")


def _read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def _installer_block():
    m = re.search(r"^# >>> suite folder\n(.*?)^# <<< suite folder\n", _read("install_dwr_suite_mac.sh"), re.S | re.M)
    assert m, "marker lines '# >>> suite folder' / '# <<< suite folder' not found in the installer"
    return m.group(1)


def _fallback_lines(script, var):
    """The two lines that set VAR to the new folder and then to the old one (shell scripts)."""
    text = _read(script)
    m = re.search(r'^(%s="\$HOME/damit-dam-suite"\n(?:if|\[).*\n)' % var, text, re.M)
    assert m, "no suite-folder fallback for %s in %s" % (var, script)
    return m.group(1)


class Home(unittest.TestCase):
    """A fresh $HOME per test, with helpers to lay out the old and new suite folders."""

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="suite-folder-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.old = os.path.join(self.home, "dwr-dam-suite")
        self.new = os.path.join(self.home, "damit-dam-suite")

    def mk(self, rel, *files):
        d = os.path.join(self.home, rel)
        os.makedirs(d, exist_ok=True)
        for f in files:
            open(os.path.join(d, f), "w").close()
        return d

    def link(self, target, name):
        os.symlink(target, name)

    def real(self, p):
        return os.path.realpath(p)


@unittest.skipUnless(BASH, "bash not found")
class InstallerMigration(Home):
    def run_block(self, mode="install", env=None):
        script = (
            'set -euo pipefail\nMODE=%s\n'
            'warn() { echo "WARN: $*" >&2; }\n'
            'die() { echo "DIE: $*" >&2; exit 1; }\n'
            'PREFIX="${DS_PREFIX:-$HOME/damit-dam-suite}"\n'
            '%s\necho "PREFIX=$PREFIX"\n' % (mode, _installer_block())
        )
        e = {"PATH": os.environ["PATH"], "HOME": self.home}
        e.update(env or {})
        r = subprocess.run([BASH, "-c", script], env=e, capture_output=True, text=True)
        prefix = None
        for line in r.stdout.splitlines():
            if line.startswith("PREFIX="):
                prefix = line[len("PREFIX="):]
        return r.returncode, prefix, r.stdout + r.stderr

    def test_old_real_folder_is_renamed_and_left_as_a_link(self):
        self.mk("dwr-dam-suite/data")
        self.mk("dwr-dam-suite", "damsafety_env.sh")
        rc, prefix, out = self.run_block()
        self.assertEqual(rc, 0, out)
        self.assertEqual(prefix, self.new)
        self.assertTrue(os.path.isfile(os.path.join(self.new, "damsafety_env.sh")))
        self.assertTrue(os.path.islink(self.old))
        self.assertEqual(self.real(self.old), self.new)

    def test_second_run_after_the_rename_moves_nothing(self):
        self.mk("dwr-dam-suite/data")
        self.assertEqual(self.run_block()[0], 0)
        before = sorted(os.listdir(self.home))
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix, sorted(os.listdir(self.home))), (0, self.new, before), out)
        self.assertNotIn("Renamed", out)

    def test_check_reads_the_old_folder_and_moves_nothing(self):
        self.mk("dwr-dam-suite/data")
        rc, prefix, out = self.run_block("check")
        self.assertEqual((rc, prefix), (0, self.old), out)
        self.assertFalse(os.path.islink(self.old))
        self.assertFalse(os.path.exists(self.new))

    def test_empty_new_folder_is_replaced(self):
        self.mk("dwr-dam-suite/x")
        self.mk("damit-dam-suite")
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertTrue(os.path.isdir(os.path.join(self.new, "x")))
        self.assertTrue(os.path.islink(self.old))

    def test_new_folder_with_only_finder_files_counts_as_empty(self):
        self.mk("dwr-dam-suite/x")
        self.mk("damit-dam-suite", ".DS_Store", ".localized", "._junk")
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertTrue(os.path.isdir(os.path.join(self.new, "x")))
        self.assertFalse(os.path.exists(os.path.join(self.new, ".DS_Store")))

    def test_check_with_an_empty_new_folder_reports_on_the_old_one(self):
        self.mk("dwr-dam-suite/x")
        self.mk("damit-dam-suite", ".DS_Store")
        rc, prefix, out = self.run_block("check")
        self.assertEqual((rc, prefix), (0, self.old), out)
        self.assertTrue(os.path.exists(os.path.join(self.new, ".DS_Store")))

    def test_both_folders_full_stops_the_install_and_moves_nothing(self):
        self.mk("dwr-dam-suite/x")
        self.mk("damit-dam-suite/y")
        rc, prefix, out = self.run_block()
        self.assertNotEqual(rc, 0)
        self.assertIn("Both", out)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "x")))
        self.assertTrue(os.path.isdir(os.path.join(self.new, "y")))
        self.assertFalse(os.path.islink(self.old))

    def test_check_with_both_full_reports_on_the_folder_holding_the_env_file(self):
        self.mk("dwr-dam-suite/x")
        self.mk("damit-dam-suite/y")
        rc, prefix, out = self.run_block("check")
        self.assertEqual((rc, prefix), (0, self.old), out)
        self.assertIn("WARNING", out)
        open(os.path.join(self.new, "damsafety_env.sh"), "w").close()
        rc, prefix, out = self.run_block("check")
        self.assertEqual((rc, prefix), (0, self.new), out)

    def test_old_folder_holding_only_finder_files_is_still_renamed(self):
        self.mk("dwr-dam-suite", ".DS_Store")
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertTrue(os.path.islink(self.old))

    def test_fresh_home_creates_nothing_here_and_no_old_link(self):
        for mode in ("install", "check"):
            rc, prefix, out = self.run_block(mode)
            self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertEqual(os.listdir(self.home), [])

    def test_old_link_to_another_disk_is_kept_and_the_new_name_links_to_it(self):
        self.mk("disk/suite/data")
        suite = self.mk("disk/suite", "damsafety_env.sh")
        self.link(suite, self.old)
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertTrue(os.path.islink(self.new))
        self.assertEqual(self.real(self.new), self.real(suite))
        self.assertEqual(os.readlink(self.old), suite)
        self.assertTrue(os.path.isfile(os.path.join(self.new, "damsafety_env.sh")))
        before = sorted(os.listdir(self.home))
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix, sorted(os.listdir(self.home))), (0, self.new, before), out)

    def test_old_link_to_another_disk_with_an_empty_new_folder(self):
        suite = os.path.dirname(self.mk("disk/suite/data"))
        self.link(suite, self.old)
        self.mk("damit-dam-suite", ".DS_Store")
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertEqual(self.real(self.new), self.real(suite))

    def test_check_with_an_old_link_to_another_disk_reads_it_and_creates_nothing(self):
        suite = os.path.dirname(self.mk("disk/suite/data"))
        self.link(suite, self.old)
        rc, prefix, out = self.run_block("check")
        self.assertEqual((rc, prefix), (0, self.old), out)
        self.assertFalse(os.path.lexists(self.new))

    def test_old_link_to_another_disk_and_a_full_new_folder_stops(self):
        suite = os.path.dirname(self.mk("disk/suite/data"))
        self.link(suite, self.old)
        self.mk("damit-dam-suite/y")
        rc, prefix, out = self.run_block()
        self.assertNotEqual(rc, 0)
        self.assertIn("Both", out)
        self.assertFalse(os.path.islink(self.new))

    def test_old_link_to_the_new_folder_is_left_alone(self):
        self.mk("damit-dam-suite/a")
        self.link(self.new, self.old)
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertEqual(os.readlink(self.old), self.new)

    def test_dangling_old_link_is_ignored(self):
        self.link(os.path.join(self.home, "gone"), self.old)
        rc, prefix, out = self.run_block()
        self.assertEqual((rc, prefix), (0, self.new), out)
        self.assertFalse(os.path.lexists(self.new))

    def test_ds_prefix_override_disables_every_move(self):
        self.mk("dwr-dam-suite/x")
        other = os.path.join(self.home, "elsewhere")
        rc, prefix, out = self.run_block(env={"DS_PREFIX": other})
        self.assertEqual((rc, prefix), (0, other), out)
        self.assertFalse(os.path.islink(self.old))
        self.assertFalse(os.path.exists(self.new))


@unittest.skipUnless(BASH, "bash not found")
class ScriptFallbacks(Home):
    """~/dwr-dam-suite is used only while ~/damit-dam-suite has no damsafety_env.sh."""

    SCRIPTS = (
        ("get_lidar_tiles.sh", "SUITE_HOME"),
        ("run_finder_statewide.sh", "SUITE_HOME"),
        ("run_nickreview.sh", "SUITE_HOME"),
        ("use_local_terrain.sh", "SUITE_HOME"),
        (os.path.join("lisflood", "build_lisflood.sh"), "OUT"),
    )

    def resolve(self, script, var):
        code = _fallback_lines(script, var) + 'echo "$%s"\n' % var
        r = subprocess.run([BASH, "-c", code], env={"PATH": os.environ["PATH"], "HOME": self.home},
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def every(self, expected):
        for script, var in self.SCRIPTS:
            with self.subTest(script=script):
                self.assertEqual(self.resolve(script, var), expected)

    def test_nothing_installed_uses_the_new_folder(self):
        self.every(self.new)

    def test_unmoved_old_folder_is_used(self):
        self.mk("dwr-dam-suite", "damsafety_env.sh")
        self.every(self.old)

    def test_unmoved_old_link_to_another_disk_is_used(self):
        suite = self.mk("disk/suite", "damsafety_env.sh")
        self.link(suite, self.old)
        self.every(self.old)

    def test_new_folder_with_the_env_file_wins(self):
        self.mk("dwr-dam-suite", "damsafety_env.sh")
        self.mk("damit-dam-suite", "damsafety_env.sh")
        self.every(self.new)

    def test_new_folder_without_the_env_file_loses_to_a_full_old_one(self):
        self.mk("dwr-dam-suite", "damsafety_env.sh")
        self.mk("damit-dam-suite", "y")
        self.every(self.old)

    def test_after_the_rename_the_new_folder_is_used(self):
        self.mk("damit-dam-suite", "damsafety_env.sh")
        self.link(self.new, self.old)
        self.every(self.new)

    def test_old_link_to_the_new_folder_before_the_env_file_exists_is_harmless(self):
        self.mk("damit-dam-suite", "a")
        self.link(self.new, self.old)
        self.assertEqual(self.real(self.resolve("run_nickreview.sh", "SUITE_HOME")), self.new)

    def test_dangling_old_link_is_not_used(self):
        self.link(os.path.join(self.home, "gone"), self.old)
        self.every(self.new)


def _load(name, fname):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fname))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PythonHelpers(Home):
    def setUp(self):
        super().setUp()
        saved = os.environ.get("HOME")
        os.environ["HOME"] = self.home

        def restore():
            if saved is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = saved
        self.addCleanup(restore)

    def test_suite_home(self):
        nm = _load("nickreview_mac_t", "nickreview_mac.py")
        self.assertEqual(nm.suite_home(), self.new)
        suite = self.mk("disk/suite")
        self.link(suite, self.old)
        self.assertEqual(nm.suite_home(), self.old)
        open(os.path.join(self.mk("damit-dam-suite"), "damsafety_env.sh"), "w").close()
        self.assertEqual(nm.suite_home(), self.new)

    def test_suite_home_with_both_folders_follows_the_env_file(self):
        nm = _load("nickreview_mac_t2", "nickreview_mac.py")
        self.mk("dwr-dam-suite")
        self.mk("damit-dam-suite", "y")
        self.assertEqual(nm.suite_home(), self.old)
        open(os.path.join(self.new, "damsafety_env.sh"), "w").close()
        self.assertEqual(nm.suite_home(), self.new)

    def test_check_fv_tiles_searches_one_entry_per_real_folder(self):
        cf = _load("check_fv_tiles_t", "check_fv_tiles.py")
        self.mk("damit-dam-suite")
        self.link(self.new, self.old)
        roots = [os.path.realpath(r) for r in cf._roots([])]
        self.assertEqual(roots.count(self.new), 1)
        self.assertEqual(len(roots), len(set(roots)))

    def test_check_fv_tiles_keeps_an_unmoved_old_folder(self):
        cf = _load("check_fv_tiles_t2", "check_fv_tiles.py")
        self.mk("dwr-dam-suite")
        roots = [os.path.realpath(r) for r in cf._roots([])]
        self.assertIn(self.old, roots)

    def test_check_terrain_breach_looks_in_both_names(self):
        tb = _load("check_terrain_breach_t", "check_terrain_breach.py")
        roots = [os.path.expanduser(r) for r in tb._roots([])]
        self.assertLess(roots.index(self.new), roots.index(self.old))


def _dams_step():
    for m in re.finditer(r"<<'PY'\n(.*?)\nPY\n", _read("install_dwr_suite_mac.sh"), re.S):
        if "ndsuite/dams_folder" in m.group(1):
            return m.group(1)
    raise AssertionError("the installer's QGIS settings step was not found")


class DamsFolderStep(Home):
    """The installer's profile step: which ndsuite/dams_folder it writes, and what it leaves."""

    def run_step(self, stored, dams, forced=False):
        values = {} if stored is None else {"ndsuite/dams_folder": stored}

        class QSettings(object):
            IniFormat = 1

            def __init__(self, *a):
                pass

            def value(self, key, default=None):
                return values.get(key, default)

            def setValue(self, key, val):
                values[key] = val

            def sync(self):
                pass

        mods = {}
        for name in ("qgis", "qgis.PyQt", "qgis.PyQt.QtCore"):
            mods[name] = types.ModuleType(name)
        mods["qgis.PyQt.QtCore"].QSettings = QSettings
        argv = ["-", os.path.join(self.home, "QGIS3.ini"), "/py", "/lf", "4", dams, "DamSafety_Core"]
        saved_argv, saved_mods, saved_env = sys.argv, {k: sys.modules.get(k) for k in mods}, os.environ.get("DS_DAMS_FOLDER")
        sys.argv = argv
        sys.modules.update(mods)
        if forced:
            os.environ["DS_DAMS_FOLDER"] = dams
        else:
            os.environ.pop("DS_DAMS_FOLDER", None)
        try:
            with open(os.devnull, "w") as dn:
                saved_out, sys.stdout = sys.stdout, dn
                try:
                    exec(compile(_dams_step(), "installer-step", "exec"), {"__name__": "__main__"})
                finally:
                    sys.stdout = saved_out
        finally:
            sys.argv = saved_argv
            for k, v in saved_mods.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
            if saved_env is None:
                os.environ.pop("DS_DAMS_FOLDER", None)
            else:
                os.environ["DS_DAMS_FOLDER"] = saved_env
        return values.get("ndsuite/dams_folder")

    def test_empty_value_gets_the_suite_default_and_the_folder_is_made(self):
        dams = os.path.join(self.home, "DamSafety", "Dams")
        self.assertEqual(self.run_step(None, dams), dams)
        self.assertTrue(os.path.isdir(dams))

    def test_the_old_absaraka_default_is_replaced(self):
        dams = os.path.join(self.home, "DamSafety", "Dams")
        for old in (self.home + "/dwr-dam-suite/absaraka-run/Dams", self.home + "/damit-dam-suite/absaraka-run/Dams/"):
            self.assertEqual(self.run_step(old, dams), dams)

    def test_a_folder_the_user_chose_is_kept_and_no_default_folder_is_made(self):
        dams = os.path.join(self.home, "DamSafety", "Dams")
        mine = "/Volumes/Work/Dams"
        self.assertEqual(self.run_step(mine, dams), mine)
        self.assertFalse(os.path.exists(dams))

    def test_ds_dams_folder_overrides_an_earlier_choice(self):
        dams = os.path.join(self.home, "other", "Dams")
        self.assertEqual(self.run_step("/Volumes/Work/Dams", dams, forced=True), dams)
        self.assertTrue(os.path.isdir(dams))


if __name__ == "__main__":
    unittest.main()
