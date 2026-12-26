#!/usr/bin/env python3
"""tools/ci_checks.py gates: version bookkeeping (Docs & QA 2026-10-21: RELEASE vs metadata.txt
vs Hazard constants.PLUGIN_VERSION, versions never lower than the base branch, no changelog entry
of the base dropped) and, since DamSafety Core 1.0.0, "no vendored copy" (every plugin's
damsuite/ is the alias shim, every shared window file the three-line shim). Pure stdlib + git;
builds a throw-away repo per test.

    python3 tools/test_ci_checks.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_checks as C  # noqa: E402

VERSIONS = '''PLUGINS = {"ndhazard": "DamSafety_Hazard",
           "ndbreach": "DamSafety_Runner"}
RELEASE = {"ndhazard": "%s", "ndbreach": "%s"}
'''
HZ_META = """[general]
name=DamSafety Hazard
version=%s
changelog=
%s
tags=x
"""
RN_META = """[general]
name=DamSafety Runner
version=%s
changelog=%s
tags=x
"""
CHANGELOG = """# Changelog

## 2026-10-21
%s
## 2026-10-20
- **Hazard 2.18.51: hazard tables.** text
"""


def _w(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _tree(root, hz="2.18.52", rn="3.10.53", hz_entries=("2.18.52", "2.18.51"),
          rn_entries=("3.10.53", "3.10.52"), bullets=("- **Runner 3.10.53: arrival.** text",),
          const=None, readme=None):
    _w(root, C.CORE_VERSIONS, VERSIONS % (hz, rn))
    _w(root, "DamSafety_Hazard/metadata.txt", HZ_META % (hz, "\n".join(
        "    {} - 2026-10-21 (x)\n      * y".format(v) for v in hz_entries)))
    _w(root, "DamSafety_Runner/metadata.txt", RN_META % (rn, "\n    ".join(
        "{} (2026-10-21; x)\n    * y".format(v) for v in rn_entries)))
    _w(root, "DamSafety_Hazard/constants.py", 'PLUGIN_VERSION = "%s"\n' % (const or hz))
    _w(root, "DamSafety_Hazard/README.txt",
       "ND Dam Hazard Classification Helper - Version %s\n" % (readme or hz))
    _w(root, "docs/CHANGELOG.md", CHANGELOG % "\n".join(bullets))


def _git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root,
                   check=True, capture_output=True)


class Repo(object):
    """A repo whose first commit is 'main' (branch base), then the working tree is changed."""

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix="ci_checks_")
        _tree(self.root)
        _git(self.root, "init", "-q")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "main")
        _git(self.root, "branch", "-f", "basemain")
        return self.root

    def __exit__(self, *a):
        shutil.rmtree(self.root, ignore_errors=True)


def _problems(root, ref="basemain"):
    problems = []
    C.check_version_bookkeeping(problems, root)
    C.check_against_base(problems, root, ref)
    return problems


def test_consistent_bump_passes():
    with Repo() as root:
        assert _problems(root) == [], _problems(root)
        _tree(root, hz="2.18.54", hz_entries=("2.18.54", "2.18.52", "2.18.51"),
              bullets=("- **Hazard 2.18.54: inventory.** t", "- **Runner 3.10.53: arrival.** text"))
        assert _problems(root) == [], _problems(root)


def test_release_not_matching_metadata_fails():
    with Repo() as root:
        _tree(root)
        _w(root, C.CORE_VERSIONS, VERSIONS % ("2.18.53", "3.10.53"))
        p = _problems(root)
        assert any("RELEASE['ndhazard'] = 2.18.53 but DamSafety_Hazard/metadata.txt version="
                   "2.18.52" in x for x in p), p


def test_hazard_plugin_version_and_readme_must_match():
    with Repo() as root:
        _tree(root, const="2.18.50", readme="2.18.49")
        p = _problems(root)
        assert any("PLUGIN_VERSION 2.18.50 != metadata.txt 2.18.52" in x for x in p), p
        assert any("README.txt says Version 2.18.49" in x for x in p), p


def test_version_lower_than_main_fails():
    with Repo() as root:
        _tree(root, hz="2.18.50", hz_entries=("2.18.50", "2.18.52", "2.18.51"))
        p = _problems(root)
        assert any("DamSafety_Hazard: version 2.18.50 is lower than 2.18.52" in x for x in p), p
        assert any("RELEASE['ndhazard'] 2.18.50 is lower" in x for x in p), p
        # the newest changelog entry above version= is caught too
        _tree(root, hz="2.18.52", hz_entries=("2.18.53", "2.18.52", "2.18.51"))
        assert any("newest entry 2.18.53 is above version=2.18.52" in x for x in _problems(root))


def test_dropped_changelog_entries_fail():
    with Repo() as root:
        # a merge that took the branch's side: main's 2.18.51 and 3.10.52 entries are gone
        _tree(root, hz="2.18.53", rn="3.10.56", hz_entries=("2.18.53", "2.18.52"),
              rn_entries=("3.10.56", "3.10.53"), bullets=("- **Hazard 2.18.53: x.** t",))
        p = _problems(root)
        assert any("DamSafety_Hazard: changelog entries on basemain are missing: 2.18.51" in x
                   for x in p), p
        assert any("DamSafety_Runner: changelog entries on basemain are missing: 3.10.52" in x
                   for x in p), p
        assert any("docs/CHANGELOG.md: 1 entr(ies)" in x and "Runner 3.10.53" in x
                   for x in p), p


def test_reworded_changelog_summary_is_not_dropped():
    # an entry is keyed by its versions (before ":" or " ("), so rewording the rest is fine
    assert C.changelog_md_entries("- **Runner 3.10.53: arrival.** t") == \
        C.changelog_md_entries("- **Runner 3.10.53: arrival time, reworded.** t")
    assert C.changelog_md_entries("- **Colours (Hazard 2.18.46; a: b):** t") == {"Colours"}


def test_no_base_branch_is_a_notice_not_a_failure():
    with Repo() as root:
        old = os.environ.get("CI_BASE_REF")
        os.environ["CI_BASE_REF"] = "no-such-branch"
        try:
            assert C.base_ref(root) is None
            problems = []
            C.check_against_base(problems, root)
            assert problems == []
        finally:
            if old is None:
                os.environ.pop("CI_BASE_REF", None)
            else:
                os.environ["CI_BASE_REF"] = old


def test_base_branch_with_versions_py_at_its_old_path():
    """A base that predates Core 1.0.0 keeps versions.py at shared/damsuite/: the 'RELEASE only
    goes up' comparison reads it there."""
    with Repo() as root:
        old = C._read(os.path.join(root, C.CORE_VERSIONS))
        _w(root, "shared/damsuite/versions.py", old)        # the pre-Core layout, committed
        os.remove(os.path.join(root, C.CORE_VERSIONS))
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "pre-core")
        _git(root, "branch", "-f", "oldbase")
        _w(root, C.CORE_VERSIONS, VERSIONS % ("2.18.50", "3.10.53"))
        os.remove(os.path.join(root, "shared", "damsuite", "versions.py"))
        p = []
        C.check_against_base(p, root, "oldbase")
        assert any("RELEASE['ndhazard'] 2.18.50 is lower than 2.18.52" in x for x in p), p


DAMSUITE_SHIM = ('"""shim"""\nfrom DamSafety_Core import alias as _alias\n'
                 '_alias.install(__name__)\n')


def test_no_vendored_copy_gate():
    problems = []                                 # the real tree: shims only, FILES.json current
    C.check_no_vendored_copy(problems)
    assert problems == [], problems
    root = tempfile.mkdtemp(prefix="vendored_")
    try:
        _w(root, "DamSafety_Core/damsuite/__init__.py", "")
        import damsuite_files
        damsuite_files.write(os.path.join(root, "DamSafety_Core", "damsuite"))
        for p in C.DAMSUITE_SHIM_PLUGINS:
            _w(root, p + "/damsuite/__init__.py", DAMSUITE_SHIM)
            _w(root, p + "/metadata.txt", "[general]\nversion=1.0.0\nplugin_dependencies=DamSafety Core\n")
        for name, plugins in C.UI_SHIMS.items():
            for p in plugins:
                _w(root, p + "/" + name, C.UI_SHIM_TEXT.format(name=name[:-3]))
        for name, plugins in C.DAMSUITE_ROOT_SHIMS.items():
            for p in plugins:
                _w(root, p + "/" + name, C.DS_SHIM_TEXT.format(name=name[:-3]))
        assert C.damsuite_shim_problems(root) == [] and C.ui_shim_problems(root) == []
        # a comment-only variation of the shim passes; a vendored module, an extra statement,
        # a hand-written window file and a missing dependency each fail
        _w(root, "DamSafety_Runner/damsuite/__init__.py",
           "# a comment\n" + DAMSUITE_SHIM.replace("_alias.install", "_alias.install"))
        assert C.damsuite_shim_problems(root) == []
        _w(root, "DamSafety_Runner/damsuite/tm11_curves.py", "CURVES = {}\n")
        _w(root, "DamSafety_Hazard/damsuite/__init__.py", DAMSUITE_SHIM + "SUITE_VERSION = '1'\n")
        _w(root, "DamSafety_Screening/tokens.py", "TOKENS = {}\n")
        _w(root, "DamSafety_Setup/suite_fill.py", "def scan(f):\n    return {}, []\n")
        _w(root, "DamSafety_PMP/metadata.txt", "[general]\nversion=1.0.0\n")
        os.remove(os.path.join(root, "DamSafety_Data", "ui_fit.py"))
        problems = []
        C.check_no_vendored_copy(problems, root)
        text = "\n".join(problems)
        for want in ("DamSafety_Runner/damsuite/ holds tm11_curves.py - a vendored copy",
                     "DamSafety_Hazard/damsuite/__init__.py is not the alias shim",
                     "DamSafety_Screening/tokens.py is not the three-line shim",
                     "DamSafety_Setup/suite_fill.py is not the three-line shim",
                     "DamSafety_Data/ui_fit.py missing",
                     "DamSafety_PMP: metadata.txt needs plugin_dependencies=DamSafety Core"):
            assert want in text, (want, problems)
        assert len(problems) == 6, problems
        # a stale FILES.json (a damsuite file edited without the manifest) is caught too
        _w(root, "DamSafety_Core/damsuite/__init__.py", "SUITE_VERSION = '2'\n")
        problems = []
        C.check_no_vendored_copy(problems, root)
        assert any("FILES.json" in x and "stale" in x for x in problems), problems
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_parsers_on_the_real_tree():
    root = C.ROOT
    hz = C._read(os.path.join(root, "DamSafety_Hazard", "metadata.txt"))
    rn = C._read(os.path.join(root, "DamSafety_Runner", "metadata.txt"))
    assert C.changelog_versions(hz)[0] == C.metadata_version(hz)
    assert C.changelog_versions(rn)[0] == C.metadata_version(rn)
    assert len(C.changelog_md_entries(C._read(os.path.join(root, "docs", "CHANGELOG.md")))) > 10
    problems = []
    C.check_version_bookkeeping(problems)
    assert problems == [], problems


QT6_BAD = {
    "pkg/a_image.py": "from qgis.PyQt.QtGui import QImage\nimg = QImage(1, 2, QImage.Format_RGB32)\n",
    "pkg/a_io.py": "buf.open(QIODevice.WriteOnly)\n",
    "pkg/a_paint.py": "p.setRenderHint(QPainter.Antialiasing, True)\n",
    "pkg/a_net.py": ("s = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)\n"
                     "ok = (reply.error() == QNetworkReply.NoError)\n"),
    "pkg/a_role.py": "item.setData(Qt.UserRole, v)\n",
    "pkg/a_field.py": 'f = QgsField("x", 10)\ng = QgsField("y", QVariant.String)\n',
}
QT6_GOOD = {
    "pkg/b_scoped.py": (
        "a = QImage.Format.Format_RGB32\n"
        "b = QIODevice.OpenModeFlag.WriteOnly\n"
        "c = QPainter.RenderHint.Antialiasing\n"
        "d = QNetworkRequest.Attribute.HttpStatusCodeAttribute\n"
        "e = QNetworkReply.NetworkError.NoError\n"
        "g = Qt.ItemDataRole.UserRole\n"
        'h = QgsField("x", FT_STRING)\n'
        'i = QgsField("y", QMetaType.Type.QString)\n'),
    "pkg/b_guarded.py": (
        'fmt = QImage.Format_RGB32 if hasattr(QImage, "Format_RGB32") else None\n'
        "hint = QPainter.Antialiasing  # qt6-ok\n"),
    "pkg/b_prose.py": (
        '"""Docstring naming the Qt5 spellings QImage.Format_RGB32 and Qt.UserRole."""\n'
        "x = 1  # comment: QIODevice.WriteOnly and QNetworkReply.NoError\n"),
    "pkg/compat.py": "s = QVariant.String\nw = QIODevice.WriteOnly\n",
    "pkg/qgis_mock/qgis.py": "UserRole = 256\nVAL = QImage.Format_RGB32\n",
}


def test_qt6_enum_lint_fires_and_allows():
    root = tempfile.mkdtemp(prefix="qt6_lint_")
    try:
        for rel, text in dict(QT6_BAD, **QT6_GOOD).items():
            _w(root, rel, text)
        hits = C.scan_qt6_enums(root)
        hit_files = {h[0].replace(os.sep, "/") for h in hits}
        for rel in QT6_BAD:                       # every bad spelling is caught
            assert rel in hit_files, (rel, sorted(hit_files))
        for rel in QT6_GOOD:                      # scoped / compat / guarded / prose / mock: allowed
            assert rel not in hit_files, (rel, sorted(hit_files))
        labels = " ".join(h[2] for h in hits)     # both field-type forms and both network enums
        assert "bare-int" in labels and "QVariant type" in labels, labels
        assert "QNetworkRequest" in labels and "QNetworkReply" in labels, labels
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_qt6_enum_lint_clean_on_the_real_tree():
    hits = C.scan_qt6_enums(C.ROOT)
    assert hits == [], ["{}:{} {}".format(h[0], h[1], h[2]) for h in hits]


def test_message_box_checks_rule_is_clean_on_the_real_tree():
    """2026-11-08: no QMessageBox.warning / .critical in a run handler of a window file (the
    rule itself is tested by tools/test_gui_lint.py)."""
    problems = []
    C.check_message_box_checks(problems)
    assert problems == [], problems


def test_qt6_metadata():
    problems = []                                 # every plugin of the real tree declares QGIS 4
    C.check_qt6_metadata(problems)
    assert problems == [], problems
    root = tempfile.mkdtemp(prefix="qt6_meta_")
    try:
        _w(root, "DamSafety_Hazard/metadata.txt",
           "[general]\nqgisMaximumVersion=4.99\nsupportsQt6=True\nversion=1.0.0\n")
        _w(root, "DamSafety_Runner/metadata.txt",          # a changelog mention does not count
           "[general]\nqgisMaximumVersion=3.99\nchangelog=1.0 - supportsQt6=True\n")
        _w(root, "DamSafety_PMP/metadata.txt", "[general]\nsupportsQt6=False\n")
        _w(root, "DamSafety_Data/metadata.txt",            # 4.0 would still hide it on QGIS 4.2
           "[general]\nqgisMaximumVersion=4.0\nsupportsQt6=True\n")
        C.check_qt6_metadata(problems, root)
        text = "\n".join(problems)
        for want in ("DamSafety_Runner: metadata.txt needs supportsQt6=True",
                     "DamSafety_Runner: metadata.txt qgisMaximumVersion=3.99",
                     "DamSafety_PMP: metadata.txt needs supportsQt6=True",
                     "DamSafety_PMP: metadata.txt qgisMaximumVersion=None",
                     "DamSafety_Data: metadata.txt qgisMaximumVersion=4.0"):
            assert want in text, (want, problems)
        assert len(problems) == 5, problems       # Hazard (both keys right) passes
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mac_lisflood_patch_gate():
    problems = []                                 # the real tree: the 8.3 diff carries every edit
    C.check_mac_lisflood_patch(problems)
    assert problems == [], problems
    root = tempfile.mkdtemp(prefix="mac_patch_")
    try:
        real = open(os.path.join(C.ROOT, C.RUNNER_PATCHER), encoding="utf-8").read()
        _w(root, C.MAC_PATCH, open(os.path.join(C.ROOT, C.MAC_PATCH), encoding="utf-8").read())
        # a new Runner edit that the Mac diff does not carry
        _w(root, C.RUNNER_PATCHER, real.replace("EDITS = [", 'EDITS = [\n    ("pars.cpp", "a;", '
                                                '"a;\\n\\tnew_keyword_x;", "new_keyword_x"),', 1))
        C.check_mac_lisflood_patch(problems, root)
        assert len(problems) == 1 and "new_keyword_x" in problems[0], problems
        problems[:] = []                          # no Mac package: nothing to check
        os.remove(os.path.join(root, C.MAC_PATCH))
        C.check_mac_lisflood_patch(problems, root)
        assert problems == [], problems
    finally:
        shutil.rmtree(root, ignore_errors=True)

def test_merge_markers():
    problems = []                                 # the real tree is clean
    C.check_merge_markers(problems)
    assert problems == [], problems
    root = tempfile.mkdtemp(prefix="markers_")
    try:
        _w(root, "docs/CHANGELOG.md", "# Changelog\n" + "<" * 7 + " HEAD\n- a\n=======\n- b\n"
                                      + ">" * 7 + " f4fdb0c (x)\n")
        # a title underline of another length is not git's separator
        _w(root, "DamSafety_Hazard/README.txt", "Title\n" + "=" * 52 + "\nAb\n" + "=" * 6 + "\n")
        # a bare separator left alone after the other markers were removed by hand
        _w(root, "docs/notes.txt", "kept a\n" + "=" * 7 + "\nkept b\n" + "=" * 7 + "  \n")
        _w(root, C.CORE_VERSIONS, 'RELEASE = {"a": "1"}\nRELEASE = {"a": "1"}\n')
        C.check_merge_markers(problems, root)
        text = "\n".join(problems)
        assert len(problems) == 5, problems
        assert "docs/CHANGELOG.md:2" in text and "docs/CHANGELOG.md:6" in text, problems
        assert "docs/CHANGELOG.md:4" in text and "docs/notes.txt:2" in text, problems
        assert "docs/notes.txt:4" not in text and "README" not in text, problems
        assert "2 'RELEASE =' lines" in text, problems
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_metadata_format():
    problems = []                                 # the real tree is clean
    C.check_metadata_format(problems)
    assert problems == [], problems
    good = ("[general]\nname=X\nversion=1.0.1\nchangelog=1.0.1 (a 5 %% gain)\n"
            "    1.0.0 first\nabout=Long\n  text\nhasProcessingProvider=yes\nicon=icon.svg\n")
    assert C.metadata_read_errors(good) == [] and C.metadata_continuations(good) == []
    # a bare % (QGIS's read fails, the Plugin Manager shows an empty changelog)
    bad = good.replace("5 %% gain", "5 % gain")
    errs = C.metadata_read_errors(bad)
    assert len(errs) == 1 and "changelog" in errs[0] and "%%" in errs[0], errs
    # changelog lines after hasProcessingProvider= / icon= (Hazard 2.18.66, Runner 3.10.93)
    bad = good.replace("hasProcessingProvider=yes\n", "hasProcessingProvider=yes\n"
                       "    2.18.66 - entry\n      * detail\n") + "    * stray\n"
    cont = C.metadata_continuations(bad)
    assert [(k, ln) for _i, k, ln in cont] == [("hasProcessingProvider", "2.18.66 - entry"),
                                               ("hasProcessingProvider", "* detail"),
                                               ("icon", "* stray")], cont
    import configparser
    cp = configparser.ConfigParser()
    cp.read_string(bad)
    assert cp.get("general", "hasProcessingProvider") != "yes"     # why it matters
    root = tempfile.mkdtemp(prefix="meta_")
    try:
        _w(root, "DamSafety_Hazard/metadata.txt", bad.replace("5 %% gain", "5 % gain"))
        _w(root, "DamSafety_Hazard/constants.py", 'PLUGIN_VERSION = "1"\nPLUGIN_VERSION = "1"\n')
        _w(root, "DamSafety_Runner/metadata.txt", good)
        p = []
        C.check_metadata_format(p, root)
        text = "\n".join(p)
        assert len(p) == 5, p
        assert "DamSafety_Runner" not in text and "2 PLUGIN_VERSION lines" in text, p
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_boann_names_no_other_model():
    problems = []
    C.check_boann_names(problems)
    assert problems == [], problems
    root = tempfile.mkdtemp()
    try:
        pkg = os.path.join(root, *C.BOANN_PACKAGE.split("/"))
        os.makedirs(os.path.join(pkg, "hydro"))
        with open(os.path.join(pkg, "hydro", "x.py"), "w") as f:
            f.write("# fine: Bates et al. 2010\n# as LISFLOOD-FP does\n")
        problems = []
        C.check_boann_names(problems, root)
        assert len(problems) == 1 and "hydro/x.py:2" in problems[0], problems
    finally:
        shutil.rmtree(root, True)


def test_one_boann_copy_gate():
    problems = []                                 # the real tree: one copy, shims, FILES.json current
    C.check_one_boann(problems, ref="HEAD")
    assert problems == [], problems
    import boann_files
    root = tempfile.mkdtemp(prefix="boann_")
    try:
        _w(root, "DamSafety_Core/boann/__init__.py", "")
        _w(root, "DamSafety_Core/boann/hydro/version.py", 'BOANN_VERSION = "6.3.1"\n')
        _w(root, "DamSafety_Core/boann/hydro/engine_fv.py", "X = 1\n")
        _w(root, "DamSafety_Core/boann/hydro/kernels_fv.metal", "// k\n")
        _w(root, "DamSafety_Core/boann/grid/fill.py", "Y = 1\n")
        pkg = os.path.join(root, "DamSafety_Core", "boann")
        boann_files.write(pkg)
        problems = []                             # a copy with no BOANN.lock is not a pinned copy
        C.check_one_boann(problems, root, ref="NO-SUCH-REF")
        assert any("BOANN.lock missing" in p for p in problems), problems
        _w(root, "BOANN.lock", boann_files.lock_text("0123456789abcdef" * 2 + "01234567", pkg))
        problems = []                             # and one with no license notice is not stated
        C.check_one_boann(problems, root, ref="NO-SUCH-REF")
        assert len(problems) == 4 and "BOANN_LICENSE.txt missing" in problems[0] and \
            all("LICENSE no longer excepts Boann" in p for p in problems[1:]), problems
        _w(root, "DamSafety_Core/BOANN_LICENSE.txt", "Boann - Proprietary License\n")
        _w(root, "LICENSE", "DamSafety_Core/boann/ is NOT licensed under the GNU General Public "
           "License: see DamSafety_Core/BOANN_LICENSE.txt\n")
        for rel, core in C.BOANN_SHIMS.items():
            _w(root, rel + "/__init__.py", '"""shim"""\nfrom DamSafety_Core import alias as _alias\n'
               "_alias.install(__name__, {!r})\n".format(core))
        assert C.boann_shim_problems(root) == []
        problems = []
        C.check_one_boann(problems, root, ref="NO-SUCH-REF")
        assert problems == [], problems
        # a file left in a shim folder, a shim aimed at the wrong package, a stray engine copy
        # and an edit without the manifest are each caught
        _w(root, "DamSafety_Screening/core/metalflood/engine.py", "X = 2\n")
        _w(root, "DamSafety_Runner/core/metalterrain/__init__.py",
           "from DamSafety_Core import alias as _alias\n_alias.install(__name__, 'DamSafety_Core.boann.hydro')\n")
        _w(root, "DamSafety_Finder/core/flood/engine_fv.py", "X = 3\n")
        _w(root, "DamSafety_Finder/core/flood/kernels_fv.metal", "// k\n")
        _w(root, "DamSafety_Core/boann/grid/fill.py", "Y = 2\n")
        problems = []
        C.check_one_boann(problems, root, ref="NO-SUCH-REF")
        text = "\n".join(problems)
        for want in ("DamSafety_Screening/core/metalflood/ holds engine.py - a copy of Boann",
                     "DamSafety_Runner/core/metalterrain/__init__.py is not the alias shim",
                     "DamSafety_Finder/core/flood holds a copy of Boann's engine",
                     "boann FILES.json", "stale"):
            assert want in text, (want, problems)
        # an edit to the copy that also rewrites FILES.json is still not the copy the lock names
        boann_files.write(pkg)
        assert boann_files.check(pkg) == []
        probs = boann_files.lock_problems(pkg, root)
        assert len(probs) == 1 and "is not the copy BOANN.lock names" in probs[0], probs
        # a new version with the old lock, a short commit, and a lock that is not JSON
        _w(root, "DamSafety_Core/boann/hydro/version.py", 'BOANN_VERSION = "6.3.2"\n')
        boann_files.write(pkg)
        probs = boann_files.lock_problems(pkg, root)
        assert len(probs) == 1 and "says Boann 6.3.1" in probs[0] and "says 6.3.2" in probs[0], probs
        _w(root, "BOANN.lock", boann_files.lock_text("abc1234", pkg))
        probs = boann_files.lock_problems(pkg, root)
        assert len(probs) == 1 and "not a full boann commit SHA" in probs[0], probs
        _w(root, "BOANN.lock", "boann 6.3.2 abc1234\n")
        assert boann_files.lock_problems(pkg, root) == ["BOANN.lock is not valid JSON"]
        # version rule: a changed file needs a changed BOANN_VERSION
        base = {"boann_version": "6.3.1", "files": {"hydro/engine.py": "a"}}
        assert boann_files.version_problems(base, {"boann_version": "6.3.1",
                                                   "files": {"hydro/engine.py": "a"}}) == []
        assert boann_files.version_problems(base, {"boann_version": "6.3.1",
                                                   "files": {"hydro/engine.py": "b"}})
        assert boann_files.version_problems(base, {"boann_version": "6.3.1",
                                                   "files": {"hydro/engine.py": "a", "hydro/new.py": "c"}})
        assert boann_files.version_problems(base, {"boann_version": "6.3.2",
                                                   "files": {"hydro/engine.py": "b"}}) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_boann_vendor_copies_a_commit_and_writes_the_lock():
    """--vendor takes boann/ of a commit (not the clone's working tree), refuses a commit whose
    files do not match its own FILES.json, keeps build output already in the copy, drops a file
    the commit no longer has, and writes a lock the check accepts."""
    import boann_files
    src, root = tempfile.mkdtemp(prefix="boann_src_"), tempfile.mkdtemp(prefix="boann_dst_")
    try:
        _w(src, "boann/hydro/version.py", 'BOANN_VERSION = "7.0.0"\n')
        _w(src, "boann/hydro/engine_fv.py", "X = 1\n")
        _w(src, "boann/grid/fill.py", "Y = 1\n")
        _w(src, "tests/test_x.py", "pass\n")
        _w(src, "boann/hydro/prebuilt/win-x64/lib.dll", "a release commit's library\n")
        boann_files.write(os.path.join(src, "boann"))
        _git(src, "init", "-q")
        _git(src, "add", "-A")
        _git(src, "commit", "-qm", "7.0.0")
        _w(src, "boann/hydro/engine_fv.py", "X = 'edited in the clone, not committed'\n")
        pkg = os.path.join(root, "DamSafety_Core", "boann")
        _w(root, "DamSafety_Core/boann/hydro/gone.py", "OLD = 1\n")
        _w(root, "DamSafety_Core/boann/hydro/prebuilt/linux/lib.so", "built\n")
        full = boann_files.vendor(src, "HEAD", pkg, root)
        assert len(full) == 40
        with open(os.path.join(pkg, "hydro", "engine_fv.py"), encoding="utf-8") as f:
            assert f.read() == "X = 1\n"
        assert not os.path.exists(os.path.join(pkg, "hydro", "gone.py"))
        assert os.path.isfile(os.path.join(pkg, "hydro", "prebuilt", "linux", "lib.so"))
        assert not os.path.exists(os.path.join(pkg, "hydro", "prebuilt", "win-x64"))
        assert not os.path.exists(os.path.join(root, "DamSafety_Core", "tests"))
        assert boann_files.check(pkg) == [] and boann_files.lock_problems(pkg, root) == []
        with open(os.path.join(root, "BOANN.lock"), encoding="utf-8") as f:
            lock = json.load(f)
        assert lock["commit"] == full and lock["boann_version"] == "7.0.0", lock
        # a commit whose FILES.json is stale is refused and the copy is left as it was
        _w(src, "boann/hydro/engine_fv.py", "X = 2\n")
        _git(src, "commit", "-qam", "edit without the manifest")
        try:
            boann_files.vendor(src, "HEAD", pkg, root)
        except SystemExit as e:
            assert "does not match its own FILES.json" in str(e), str(e)
        else:
            raise AssertionError("a commit with a stale FILES.json was vendored")
        assert boann_files.check(pkg) == [] and boann_files.lock_problems(pkg, root) == []
    finally:
        shutil.rmtree(src, ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)


def test_code_change_needs_a_version():
    """A plugin whose shipped files changed against the base needs a new metadata.txt version;
    tests, notes and generated manifests do not count, nor does another plugin's RELEASE bump."""
    def problems(root):
        out = []
        C.check_code_needs_version(out, root, "basemain")
        return out
    core_meta = "[general]\nname=DamSafety Core\nversion={}\n"
    with Repo() as root:
        _w(root, "DamSafety_Core/metadata.txt", core_meta.format("1.0.0"))
        _w(root, "DamSafety_Hazard/pipeline.py", "X = 1\n")
        _w(root, "DamSafety_Hazard/tests/test_x.py", "T = 1\n")
        _w(root, "DamSafety_Runner/core/workflow.py", "W = 1\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "main with code")
        _git(root, "branch", "-f", "basemain")
        assert problems(root) == []
        # not shipped code: a test, a note, a manifest, the docs
        _w(root, "DamSafety_Hazard/tests/test_x.py", "T = 2\n")
        _w(root, "DamSafety_Hazard/README.txt", "notes\n")
        _w(root, "DamSafety_Hazard/NOTES.md", "notes\n")
        _w(root, "DamSafety_Core/damsuite/FILES.json", "{}\n")
        _w(root, "docs/CHANGELOG.md", "x\n")
        _git(root, "add", "-A")
        assert problems(root) == [], problems(root)
        # a changed file, staged or not, with the old version
        _w(root, "DamSafety_Hazard/pipeline.py", "X = 2\n")
        probs = problems(root)
        assert len(probs) == 1 and probs[0].startswith("DamSafety_Hazard: 1 file(s) changed "
                                                       "(DamSafety_Hazard/pipeline.py)"), probs
        assert "still version=2.18.52" in probs[0], probs
        # a new file and a deleted file count too
        _w(root, "DamSafety_Runner/core/new.py", "N = 1\n")
        _git(root, "add", "-A")
        os.remove(os.path.join(root, "DamSafety_Runner", "core", "workflow.py"))
        probs = problems(root)
        assert len(probs) == 2 and "DamSafety_Runner: 2 file(s) changed" in probs[1], probs
        # the bump clears it; the Core's versions.py with only RELEASE moved is not Core code
        _tree(root, hz="2.18.53", rn="3.10.54", hz_entries=("2.18.53", "2.18.52", "2.18.51"),
              rn_entries=("3.10.54", "3.10.53", "3.10.52"))
        _git(root, "add", "-A")
        assert problems(root) == [], problems(root)
        # any other change to versions.py is Core code
        with open(os.path.join(root, C.CORE_VERSIONS), "a", encoding="utf-8") as f:
            f.write("EXTRA = 1\n")
        probs = problems(root)
        assert len(probs) == 1 and probs[0].startswith("DamSafety_Core: 1 file(s) changed"), probs
        _w(root, "DamSafety_Core/metadata.txt", core_meta.format("1.0.1"))
        assert problems(root) == [], problems(root)
        # a branch behind the base is compared with where it left it, not with the base's tip
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "branch")
        _git(root, "checkout", "-q", "-b", "later", "basemain")
        _w(root, "DamSafety_Hazard/pipeline.py", "X = 'main moved on'\n")
        _tree(root, hz="2.18.60", hz_entries=("2.18.60", "2.18.52", "2.18.51"))
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "main moves on")
        _git(root, "branch", "-f", "basemain")
        _git(root, "checkout", "-q", "-")
        assert problems(root) == [], problems(root)
    assert C.is_shipped_code("DamSafety_Runner/core/metalflood/__init__.py")
    assert C.is_shipped_code("DamSafety_Core/boann/hydro/kernels_fv.metal")
    assert not C.is_shipped_code("DamSafety_Runner/tests/test_boann_culvert.py")
    assert not C.is_shipped_code("DamSafety_Core/boann/FILES.json")
    assert not C.is_shipped_code("DamSafety_Runner/metadata.txt")


def test_one_damsuite_core_copy_gate():
    problems = []                         # the real tree: vendored copy current, Screening shims
    C.check_one_damsuite_core(problems)
    assert problems == [], problems
    import damsuite_core_files as D
    root = tempfile.mkdtemp(prefix="dsc_")
    try:
        pkg = os.path.join(root, "DamSafety_Core", "damsuite_core")
        _w(root, "DamSafety_Core/damsuite_core/__init__.py", '__version__ = "0.1.0"\n')
        for rel, core_rel in D.CORE_TWINS.items():
            _w(root, "DamSafety_Core/damsuite_core/" + rel, "T = 1\n")
            _w(root, core_rel, "T = 1\n")
        for folder, names in C.DSC_SHIMS.items():
            for n in names:
                _w(root, "DamSafety_Core/damsuite_core/screening/science/" + n, "X = 1\n")
                _w(root, folder + "/" + n, C.DSC_SHIM_TEXT.format(name=n[:-3]))
        D.write(pkg, "c" * 40)
        problems = []
        C.check_one_damsuite_core(problems, root)
        assert problems == [], problems
        # a hand edit of the copy, a twin drifting from the Core, a plugin copy instead of the shim
        # and a data file back in the plugin are each caught
        _w(root, "DamSafety_Core/damsuite_core/screening/science/storage.py", "X = 2\n")
        _w(root, "DamSafety_Core/damsuite/tm11_curves.py", "T = 2\n")
        _w(root, "DamSafety_Screening/core/triage.py", "def envelope():\n    pass\n")
        _w(root, "DamSafety_Screening/core/nd_counties.geojson", "{}")
        problems = []
        C.check_one_damsuite_core(problems, root)
        text = "\n".join(problems)
        for want in ("FILES.json is stale", "screening/damsuite/tm11_curves.py differs",
                     "DamSafety_Screening/core/triage.py is not the three-line shim",
                     "nd_counties.geojson is back"):
            assert want in text, (want, problems)
        # the cross-plugin identical check reads a shim as the vendored file
        assert C._identical_source(root, "DamSafety_Screening", "core/storage.py").endswith(
            os.path.join("damsuite_core", "screening", "science", "storage.py"))
        assert C._identical_source(root, "DamSafety_Screening", "core/triage.py").endswith(
            os.path.join("DamSafety_Screening", "core", "triage.py"))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                fails += 1
                import traceback
                traceback.print_exc()
                print("FAIL", name)
    print("{} failed".format(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())


def test_every_plugin_uses_the_one_dam_safety_menu():
    assert C.menu_problems() == []


def test_a_menu_of_its_own_is_reported(tmp_path):
    plug = tmp_path / "DamSafety_Extra"
    plug.mkdir()
    (plug / "plugin.py").write_text('MENU = "&Dam safety"\n'
                                    'iface.addPluginToMenu("Extra tools", action)\n')
    (plug / "tests").mkdir()
    (plug / "tests" / "test_x.py").write_text('iface.addPluginToMenu("Fake", a)\n')
    probs = C.menu_problems(str(tmp_path))
    assert len(probs) == 1 and "plugin.py:2" in probs[0] and "Extra tools" in probs[0]
