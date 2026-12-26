#!/usr/bin/env python3
"""Fast, QGIS-free merge gate. Runs the checks that need no QGIS/GDAL install and are fully
deterministic, so they can gate every PR cheaply:

  1. no vendored copy — DamSafety Core 1.0.0: every plugin's damsuite/ is exactly the two-line
                        shim onto DamSafety_Core.damsuite (no other file in the folder), every
                        plugin copy of a shared window file is the three-line shim onto
                        DamSafety_Core.ui, and the Core's damsuite/FILES.json is current
                        (tools/damsuite_files.py); every plugin but the Core names
                        plugin_dependencies=DamSafety Core
     one Boann copy    — DamSafety Core 1.7.0: Boann (flood engine + BoannGrid) lives once, in
                        DamSafety_Core/boann/; the Runner's core/metalflood + core/metalterrain
                        and Screening's core/metalflood hold only the two-line alias shim; the
                        hash manifest DamSafety_Core/boann/FILES.json (every .py, .metal, .cpp,
                        .h) is current (tools/boann_files.py); against the base branch, a change
                        to any Boann file needs a BOANN_VERSION change too; BOANN.lock names
                        the boann repository commit the copy came from and still matches it
                        (Boann is edited there and copied here: tools/boann_files.py --vendor);
                        Boann is proprietary, not GPL: DamSafety_Core/BOANN_LICENSE.txt holds
                        its terms and the repository LICENSE excepts DamSafety_Core/boann/
     one damsuite_core — DamSafety Core 1.27.0: damsuite-core (the QGIS-free core) is vendored once,
                        in DamSafety_Core/damsuite_core/, unedited: its FILES.json (repo, commit,
                        version, sha256 of every file) is current and its byte copies of Core
                        damsuite files still equal them (tools/damsuite_core_files.py); the
                        Screening's core/ copies of the files damsuite-core pins are the
                        three-line shim onto DamSafety_Core.damsuite_core.screening.science, and
                        the data files those modules read beside themselves are not duplicated
  2. version sanity   — each plugin metadata.txt has a well-formed version=
     version book      — DamSafety_Core/damsuite/versions.py RELEASE equals each plugin's
                        metadata.txt version; Hazard's constants.PLUGIN_VERSION and README.txt
                        version line agree with its metadata.txt
     qt6 metadata      — every plugin metadata.txt declares supportsQt6=True and a
                        qgisMaximumVersion of 4.99 or later (QGIS 4 / Qt6)
     vs main           — against the base branch (CI_BASE_REF, default origin/main; skipped with a
                        notice when it is not fetched): no plugin version is lower, and no
                        changelog entry of the base (metadata.txt changelog= versions,
                        docs/CHANGELOG.md bullet titles and date sections) is missing
     code and version  — against the base branch: a plugin whose shipped files changed (anything
                        in its folder but tests/, *.md, README.txt and the generated FILES.json)
                        has a new version= in its metadata.txt, so no change reaches a user
                        under an old version number
  3. compile          — py_compile every .py in the suite (catches a syntax error from a bad
                        merge across all plugins in seconds, without importing anything)
  4. window colours   — no window code writes a #rrggbb colour outside tokens.py
                        (docs/gui-grammar.md)
  5. zone colours     — the ACER TM 11 danger zones use REG_05.2026 Fig. 5.1 / 5.2's colours in
                        every style, chart and copy (DamSafety_Hazard/tests/test_zone_colors_reg05.py)
  6. golden baseline  — the built-in flood engine still reproduces the frozen regulatory numbers
                        (needs numpy, not scipy; skipped with a notice if numpy is absent)
  7. mac LISFLOOD     — tools/mac/lisflood/lisflood-8.3-ndbreach.patch (the Mac build's fallback
                        when the Runner's patcher does not apply) still adds every line the
                        Runner's scripts/patch_lisflood.py adds
  8. merge markers   — no line matching ^(<<<<<<<|=======$|>>>>>>>) (git's conflict markers,
                        the bare ======= separator included) in any tracked text file, and one
                        RELEASE = line in the Core's damsuite versions.py (a bad stacked merge)
  9. metadata format — every plugin metadata.txt reads the way QGIS reads it (configparser
                        with % interpolation: a bare % makes the value unreadable, so the Plugin
                        Manager shows an empty changelog); an indented continuation line only
                        under changelog= / description= / about= (one after another key joins
                        that key's value: hasProcessingProvider= became 'yes' + a changelog
                        entry and qgis_process skipped the provider); one PLUGIN_VERSION in
                        Hazard's constants.py

Exit non-zero on any failure. The heavier per-plugin suites (real QGIS / scipy / real engines)
run in a separate CI job that provisions QGIS; this job is the always-on hard gate.

    python3 tools/ci_checks.py
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = ("DamSafety_Hazard", "DamSafety_Runner", "DamSafety_Screening",
           "DamSafety_Data", "DamSafety_Setup", "DamSafety_PMP", "DamSafety_HazardLite",
           "DamSafety_Finder")
CORE = "DamSafety_Core"                       # the one copy of the shared code (Core 1.0.0)
CORE_VERSIONS = os.path.join(CORE, "damsuite", "versions.py")
# plugins whose damsuite/ is the shim onto the Core (Setup's used to be a three-module mini copy)
DAMSUITE_SHIM_PLUGINS = ("DamSafety_Hazard", "DamSafety_Runner", "DamSafety_Screening",
                         "DamSafety_Data", "DamSafety_Setup")
# {shared window file: plugins that carry the three-line shim onto DamSafety_Core/ui/<file>}
_HRS = ("DamSafety_Hazard", "DamSafety_Runner", "DamSafety_Screening")
UI_SHIMS = {
    "tokens.py": _HRS + ("DamSafety_Data", "DamSafety_Setup", "DamSafety_HazardLite", "DamSafety_PMP"),
    "ui_widgets.py": _HRS + ("DamSafety_Setup", "DamSafety_HazardLite", "DamSafety_PMP"),
    "ui_fit.py": _HRS + ("DamSafety_Data", "DamSafety_HazardLite", "DamSafety_PMP"),
    "suite_settings.py": _HRS,
    "suite_settings_tools.py": _HRS,
    "suite_styles.py": _HRS,
    "suite_home.py": _HRS,
    "suite_settings_window.py": _HRS,
    "tool_dialog.py": _HRS,
}
# Setup's plugin-root copies of damsuite modules: the same three-line shim onto the Core's damsuite
DAMSUITE_ROOT_SHIMS = {"suite_config.py": ("DamSafety_Setup",), "suite_fill.py": ("DamSafety_Setup",),
                       "pack_convert.py": ("DamSafety_Setup",)}
UI_SHIM_TEXT = "import sys\nfrom DamSafety_Core.ui import {name} as _m\nsys.modules[__name__] = _m\n"
DS_SHIM_TEXT = "import sys\nfrom DamSafety_Core.damsuite import {name} as _m\nsys.modules[__name__] = _m\n"
# the damsuite/__init__.py shim: a docstring, then exactly these two statements and nothing else
DAMSUITE_SHIM_CODE = ("from DamSafety_Core import alias as _alias", "_alias.install(__name__)")

# Core 1.7.0 / Boann 6.6.1: {plugin folder that used to hold a Boann copy: core package it aliases}
BOANN_SHIMS = {"DamSafety_Runner/core/metalflood": "DamSafety_Core.boann.hydro",
               "DamSafety_Runner/core/metalterrain": "DamSafety_Core.boann.grid",
               "DamSafety_Screening/core/metalflood": "DamSafety_Core.boann.hydro"}
BOANN_PACKAGE = CORE + "/boann"

# Core 1.27.0 / Screening 0.80.0: damsuite-core vendored once; the Screening's core/ files it pins
# byte for byte (damsuite_core/screening/science/SOURCE.json, the DamSafety_Screening/core ones) are
# this shim. Kept as files: hazard.py / nd_hazard.py / acer_tm11_charts.json (DamSafety Hazard's
# chart sign-off installs the signed chart file beside the Screening's nd_hazard.py), inventory.py
# (imports the plugin's dem_download) and lidar_tnm.py (QGIS's proxy via damsuite.netproxy).
DAMSUITE_CORE_PACKAGE = CORE + "/damsuite_core"
DSC_SHIM_TEXT = ("import sys\nfrom DamSafety_Core.damsuite_core.screening.science import {name} as _m\n"
                 "sys.modules[__name__] = _m\n")
DSC_SHIMS = {"DamSafety_Screening/core": (
    "aadt_join.py", "breach_dir.py", "breach_hydro.py", "dem_zunit.py", "domain.py", "dugouts.py",
    "errors.py", "estimate.py", "fv_engine.py", "gridutil.py", "hydrocond.py", "nd_counties.py",
    "proj_offline.py", "proposed.py", "reservoir.py", "road_aadt.py", "solve_gate.py",
    "solver_io.py", "storage.py", "terrain.py", "triage.py", "warp_opts.py")}
# data files the shimmed modules open beside their own __file__ (so: the vendored copy's)
DSC_NOT_DUPLICATED = ("DamSafety_Screening/core/nd_counties.geojson",
                      "DamSafety_Screening/core/nd_outline_5070.json")

# plugin-root files copied verbatim into more than one plugin (not shared via damsuite): they must
# stay byte-identical so the two tools apply the same rule. {filename: (plugins that carry it)}.
IDENTICAL_ACROSS_PLUGINS = {
    # crest_rule.py removed (audit F28): unused after midcrest; file no longer shipped
    # Runner 3.10.43 / Screening 0.17.35: gdal.Warp without the source overviews (-ovr NONE)
    "core/warp_opts.py": ("DamSafety_Runner", "DamSafety_Screening", "DamSafety_Finder"),
    # Finder 0.1.0: the pond engine of Screening tool 16, so a pond is classed the same way by
    # the tool that finds it and the tool that screens it
    "core/ponds.py": ("DamSafety_Screening", "DamSafety_Finder"),
    "core/storage.py": ("DamSafety_Screening", "DamSafety_Finder"),
    # Runner 3.10.89 / Screening 0.17.50: one rule for the elevation unit a DEM records (the
    # Runner's 'Detect from the raster' and what Download DEM tags)
    "core/dem_zunit.py": ("DamSafety_Runner", "DamSafety_Screening"),
    # Screening 0.58.0: one AADT join for roads without a count (HPMS, NDDOT count stations, ND
    # county roads), so tools 6 / 8 and the Runner's ND classification give a road the same count
    "core/aadt_join.py": ("DamSafety_Runner", "DamSafety_Screening"),
    # audit R-H1: the Suite status dock's Linux LISFLOOD-FP build applies the same patch
    "scripts/build_lisflood_linux.sh": ("DamSafety_Runner", "DamSafety_Setup"),
    "scripts/patch_lisflood.py": ("DamSafety_Runner", "DamSafety_Setup"),
    # audit F30: keep the ANUGA env script twin identical with the LISFLOOD build scripts
    "scripts/create_anuga_env.sh": ("DamSafety_Runner", "DamSafety_Setup"),
    # Data 1.5.0: the Hazard's pack engine, vendored so Data's "Build offline pack…" downloads
    # exactly what the Hazard's build_nd_pack.py does. Suite 1.18.6: build_nd_pack.py and
    # dwr_files.py are shims over damsuite/packengine.py / dwrfiles.py (edit DamSafety_Core/damsuite/)
    # audit F29: constants.py is no longer gated identical — Data owns its plugin branding
    "build_nd_pack.py": ("DamSafety_Hazard", "DamSafety_Data"),
    "osm_parse.py": ("DamSafety_Hazard", "DamSafety_Data"),
    "dwr_files.py": ("DamSafety_Hazard", "DamSafety_Data"),
    "offline_pack.py": ("DamSafety_Hazard", "DamSafety_Data"),
}


def _fail(problems, msg):
    problems.append(msg)


def _identical_source(root, plugin, name):
    """The file whose bytes stand for <plugin>/<name>: the vendored damsuite-core module when the
    plugin's file is the damsuite_core shim (Core 1.27.0), else the file itself."""
    path = os.path.join(root, plugin, name)
    folder, base = os.path.split(name)
    if base in DSC_SHIMS.get("/".join(x for x in (plugin, folder) if x), ()):
        try:
            if _read(path) == DSC_SHIM_TEXT.format(name=base[:-3]):
                return os.path.join(root, *DAMSUITE_CORE_PACKAGE.split("/"), "screening", "science",
                                    base)
        except OSError:
            pass
    return path


def check_cross_plugin_identical(problems):
    import hashlib
    for name, plugins in IDENTICAL_ACROSS_PLUGINS.items():
        shas = {}
        for p in plugins:
            try:
                with open(_identical_source(ROOT, p, name), "rb") as f:
                    shas[p] = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                _fail(problems, "{}/{} missing".format(p, name))
        if len(set(shas.values())) > 1:
            _fail(problems, "{} differs across {} (must stay byte-identical)".format(
                name, " / ".join(plugins)))


MAC_PATCH = "tools/mac/lisflood/lisflood-8.3-ndbreach.patch"
RUNNER_PATCHER = "DamSafety_Runner/scripts/patch_lisflood.py"


def patch_added_lines(text, prefix="LISFLOOD-FP-8.3/source/"):
    """{source-relative file: set of stripped '+' lines} of a unified diff."""
    added, cur = {}, None
    for line in text.splitlines():
        if line.startswith("+++ "):
            path = line[4:].split("\t")[0].strip()
            path = path[2:] if path.startswith("b/") else path
            cur = path[len(prefix):] if path.startswith(prefix) else path
            added.setdefault(cur, set())
        elif line.startswith("+") and cur is not None:
            added[cur].add(line[1:].strip())
    return added


def check_mac_lisflood_patch(problems, root=None):
    """The Mac build (tools/mac/lisflood/build_lisflood.sh) runs the Runner's own
    scripts/patch_lisflood.py and falls back to the bundled 8.3 diff: that diff must add every
    line the patcher's EDITS add, so a new Runner edit cannot be missing from a Mac build."""
    import importlib.util
    root = root or ROOT
    patch, patcher = os.path.join(root, MAC_PATCH), os.path.join(root, RUNNER_PATCHER)
    if not os.path.isfile(patch):
        return                                   # no Mac package in this tree
    spec = importlib.util.spec_from_file_location("_runner_patch_lisflood", patcher)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                 # defines EDITS and main(); runs nothing
    added = patch_added_lines(_read(patch))
    for rel, old, new, marker in mod.EDITS:
        olds = old if isinstance(old, tuple) else (old,)
        old_lines = {x.strip() for o in olds for x in o.splitlines()}
        have = added.get(rel, set())
        need = [x.strip() for x in new.splitlines() if x.strip() and x.strip() not in old_lines]
        missing = [x for x in need if x not in have]
        if missing or not any(marker in x for x in have):
            _fail(problems, "{} lacks the Runner patcher's edit of {} ({}): {}".format(
                MAC_PATCH, rel, marker, "; ".join(missing) or "marker not added"))


def _shim_statements(text):
    """The code statements of a shim module (docstring left out) as source lines, so a shim is
    judged by what it does rather than by its exact bytes."""
    import ast
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    body = list(tree.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None),
                                                               ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]                                   # the docstring
    return [ast.unparse(n) for n in body]


def damsuite_shim_problems(root=None):
    """Core 1.0.0 'no vendored copy': every plugin's damsuite/ holds exactly __init__.py (plus a
    __pycache__), and that file does nothing but install the alias onto DamSafety_Core."""
    root = root or ROOT
    out = []
    for plugin in DAMSUITE_SHIM_PLUGINS:
        folder = os.path.join(root, plugin, "damsuite")
        if not os.path.isdir(folder):
            if os.path.isdir(os.path.join(root, plugin)):
                out.append("{}/damsuite/ missing (the shim onto DamSafety_Core)".format(plugin))
            continue
        names = sorted(n for n in os.listdir(folder) if n != "__pycache__")
        extra = [n for n in names if n != "__init__.py"]
        if extra:
            out.append("{}/damsuite/ holds {} - a vendored copy; only the __init__.py shim may be "
                       "there (the code lives in DamSafety_Core/damsuite/)".format(
                           plugin, ", ".join(extra[:6]) + (" ..." if len(extra) > 6 else "")))
        init = os.path.join(folder, "__init__.py")
        if not os.path.isfile(init):
            out.append("{}/damsuite/__init__.py missing".format(plugin))
            continue
        stmts = _shim_statements(_read(init))
        if stmts != list(DAMSUITE_SHIM_CODE):
            out.append("{}/damsuite/__init__.py is not the alias shim (expected exactly: {})".format(
                plugin, "; ".join(DAMSUITE_SHIM_CODE)))
    core = os.path.join(root, CORE, "damsuite")
    if not os.path.isdir(core):
        out.append("{}/damsuite/ missing (the one copy of the shared package)".format(CORE))
    return out


def ui_shim_problems(root=None):
    """Every plugin copy of a shared window file (and Setup's root copies of damsuite modules)
    is the three-line sys.modules shim onto the Core's module."""
    root = root or ROOT
    out = []
    for table, shim, sub in ((UI_SHIMS, UI_SHIM_TEXT, "ui"),
                             (DAMSUITE_ROOT_SHIMS, DS_SHIM_TEXT, "damsuite")):
        for name in sorted(table):
            for plugin in table[name]:
                if not os.path.isdir(os.path.join(root, plugin)):
                    continue
                path = os.path.join(root, plugin, name)
                if not os.path.isfile(path):
                    out.append("{}/{} missing (the shim onto DamSafety_Core/{})".format(
                        plugin, name, sub))
                elif _read(path) != shim.format(name=name[:-3]):
                    out.append("{}/{} is not the three-line shim onto the Core's module (edit "
                               "DamSafety_Core/{}/{} instead)".format(plugin, name, sub, name))
    return out


def boann_shim_problems(root=None):
    """Core 1.7.0 'one Boann copy': each former Boann folder in a plugin holds exactly __init__.py
    (plus a __pycache__), which only installs the alias onto DamSafety_Core.boann.<hydro|grid>; no
    other plugin folder carries a Boann engine (an engine_fv.py next to a kernels_fv.metal)."""
    root = root or ROOT
    out = []
    for rel in sorted(BOANN_SHIMS):
        plugin = rel.split("/", 1)[0]
        if not os.path.isdir(os.path.join(root, plugin)):
            continue
        folder = os.path.join(root, *rel.split("/"))
        if not os.path.isdir(folder):
            out.append("{}/ missing (the shim onto {})".format(rel, BOANN_SHIMS[rel]))
            continue
        extra = sorted(n for n in os.listdir(folder) if n not in ("__init__.py", "__pycache__"))
        if extra:
            out.append("{}/ holds {} - a copy of Boann; only the __init__.py shim may be there (the "
                       "code lives in {}/)".format(rel, ", ".join(extra[:6]) +
                                                  (" ..." if len(extra) > 6 else ""), BOANN_PACKAGE))
        init = os.path.join(folder, "__init__.py")
        want = ["from DamSafety_Core import alias as _alias",
                "_alias.install(__name__, {!r})".format(BOANN_SHIMS[rel])]
        if not os.path.isfile(init):
            out.append("{}/__init__.py missing".format(rel))
        elif _shim_statements(_read(init)) != want:
            out.append("{}/__init__.py is not the alias shim (expected exactly: {})".format(
                rel, "; ".join(want)))
    core = os.path.join(root, *BOANN_PACKAGE.split("/"))
    for d, subdirs, names in os.walk(root):
        subdirs[:] = [x for x in subdirs if not x.startswith(".") and x not in
                      ("__pycache__", "node_modules")]
        if "kernels_fv.metal" in names and "engine_fv.py" in names and \
                os.path.abspath(d) != os.path.abspath(os.path.join(core, "hydro")):
            out.append("{} holds a copy of Boann's engine (it lives once, in {}/hydro)".format(
                os.path.relpath(d, root).replace(os.sep, "/"), BOANN_PACKAGE))
    return out


BOANN_LICENSE = CORE + "/BOANN_LICENSE.txt"


def boann_license_problems(root=None):
    """Boann is proprietary and the plugins are GPL: the copy's own terms are beside it
    (DamSafety_Core/BOANN_LICENSE.txt, in every Core zip) and the repository LICENSE excepts
    DamSafety_Core/boann/ from the GPL and names that file."""
    root = root or ROOT
    out = []
    path = os.path.join(root, *BOANN_LICENSE.split("/"))
    if not os.path.isfile(path) or "Proprietary License" not in _read(path):
        out.append("{} missing or not Boann's proprietary terms (Boann is not GPL)".format(
            BOANN_LICENSE))
    lic = os.path.join(root, "LICENSE")
    text = _read(lic) if os.path.isfile(lic) else ""
    for want in (BOANN_PACKAGE + "/", BOANN_LICENSE, "NOT licensed under the GNU General Public"):
        if want not in text:
            out.append("LICENSE no longer excepts Boann from the GPL (it does not say {!r})"
                       .format(want))
    return out


def check_one_boann(problems, root=None, ref=None):
    """Core 1.7.0: one copy of Boann. Shims only in the plugins; DamSafety_Core/boann/FILES.json
    current; BOANN.lock names the boann commit it was copied from and still matches it; against
    the base, changed Boann files come with a changed BOANN_VERSION."""
    root = root or ROOT
    for p in boann_shim_problems(root):
        _fail(problems, "one Boann copy: " + p)
    pkg = os.path.join(root, *BOANN_PACKAGE.split("/"))
    if not os.path.isdir(pkg):
        _fail(problems, "one Boann copy: {}/ missing".format(BOANN_PACKAGE))
        return
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import boann_files
    for p in boann_files.check(pkg):
        _fail(problems, "boann FILES.json: " + p)
    for p in boann_files.lock_problems(pkg, root):
        _fail(problems, "one Boann copy: " + p)
    for p in boann_license_problems(root):
        _fail(problems, "one Boann copy: " + p)
    ref = ref or base_ref(root)
    if not ref:
        print("  base branch not available; skipping the BOANN_VERSION comparison")
        return
    import json
    old = _git_show(root, ref, BOANN_PACKAGE + "/FILES.json")
    if old is None:
        print("  no {}/FILES.json on {} (Boann moved into the Core in this change)".format(
            BOANN_PACKAGE, ref))
        return
    try:
        base_m = json.loads(old)
    except ValueError:
        return
    for p in boann_files.version_problems(base_m, boann_files.manifest(pkg)):
        _fail(problems, "one Boann copy: " + p)


def damsuite_core_shim_problems(root=None):
    """Core 1.27.0: each DSC_SHIMS file is exactly the three-line shim, its target exists in the
    vendored copy, and no DSC_NOT_DUPLICATED data file is back in the plugin."""
    root = root or ROOT
    out = []
    science = os.path.join(root, *DAMSUITE_CORE_PACKAGE.split("/"), "screening", "science")
    for folder in sorted(DSC_SHIMS):
        if not os.path.isdir(os.path.join(root, folder.split("/", 1)[0])):
            continue
        for name in DSC_SHIMS[folder]:
            path = os.path.join(root, *folder.split("/"), name)
            if not os.path.isfile(path):
                out.append("{}/{} missing (the shim onto {}/screening/science/{})".format(
                    folder, name, DAMSUITE_CORE_PACKAGE, name))
            elif _read(path) != DSC_SHIM_TEXT.format(name=name[:-3]):
                out.append("{}/{} is not the three-line shim onto damsuite-core's copy (change "
                           "damsuite-core and re-vendor, tools/damsuite_core_files.py)".format(
                               folder, name))
            if not os.path.isfile(os.path.join(science, name)):
                out.append("{}/screening/science/{} missing (the shim's target)".format(
                    DAMSUITE_CORE_PACKAGE, name))
    for rel in DSC_NOT_DUPLICATED:
        if os.path.exists(os.path.join(root, *rel.split("/"))):
            out.append("{} is back: the module that reads it is the vendored one, which reads "
                       "its own copy beside it".format(rel))
    return out


def check_one_damsuite_core(problems, root=None):
    """Core 1.27.0: damsuite-core vendored once and unedited; the Screening's pinned copies are
    shims onto it."""
    root = root or ROOT
    pkg = os.path.join(root, *DAMSUITE_CORE_PACKAGE.split("/"))
    if not os.path.isdir(pkg):
        _fail(problems, "one damsuite_core copy: {}/ missing".format(DAMSUITE_CORE_PACKAGE))
        return
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import damsuite_core_files
    for p in damsuite_core_files.check(pkg, root):
        _fail(problems, "damsuite_core FILES.json: " + p)
    for p in damsuite_core_shim_problems(root):
        _fail(problems, "one damsuite_core copy: " + p)


# Boann 10.0.1: Boann's own files name no other flood model (it is meant to stand alone, with a
# clean provenance). Paper citations are fine; interop with other programs lives in the plugins.
OTHER_MODELS_RE = re.compile(r"lisflood|hipims|synxflow|triton|hec[-_ ]?ras|anuga|tuflow|serghei|"
                             r"geoclaw|telemac|flo-?2d|mike ?21|infoworks|\biber\b", re.I)
BOANN_TEXT_EXT = (".py", ".metal", ".cpp", ".h", ".md", ".txt", ".toml", ".json", ".cl")


def boann_name_problems(root=None):
    root = root or ROOT
    pkg = os.path.join(root, *BOANN_PACKAGE.split("/"))
    out = []
    for d, dirs, files in os.walk(pkg):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", "prebuilt")]
        for f in sorted(files):
            if not f.endswith(BOANN_TEXT_EXT):
                continue
            path = os.path.join(d, f)
            for n, line in enumerate(_read(path).splitlines(), 1):
                m = OTHER_MODELS_RE.search(line)
                if m:
                    out.append("{}:{} names another flood model ({!r})".format(
                        os.path.relpath(path, root).replace(os.sep, "/"), n, m.group(0)))
    return out


def check_boann_names(problems, root=None):
    for p in boann_name_problems(root):
        _fail(problems, "Boann names no other model: " + p)


def check_no_vendored_copy(problems, root=None):
    """Core 1.0.0: one copy of the shared code. Shims only in the plugins; the Core's
    FILES.json current; every plugin names the Core as a dependency."""
    root = root or ROOT
    for p in damsuite_shim_problems(root):
        _fail(problems, "vendored copy: " + p)
    for p in ui_shim_problems(root):
        _fail(problems, "vendored copy: " + p)
    core_pkg = os.path.join(root, CORE, "damsuite")
    if os.path.isdir(core_pkg):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import damsuite_files
        for p in damsuite_files.check(core_pkg):
            _fail(problems, "damsuite FILES.json: " + p)
    for plugin in PLUGINS:
        meta = os.path.join(root, plugin, "metadata.txt")
        if not os.path.isfile(meta):
            continue
        m = re.search(r"^plugin_dependencies\s*=\s*(.*)$", _read(meta), re.M)
        if not m or "DamSafety Core" not in [x.strip() for x in m.group(1).split(",")]:
            _fail(problems, "{}: metadata.txt needs plugin_dependencies=DamSafety Core (its "
                            "damsuite is the Core's)".format(plugin))


# Window code: the files that build windows. A colour in them comes from tokens.py
# (docs/gui-grammar.md); maps, reports and charts keep their own palettes and are not listed.
WINDOW_FILES = ("dialog.py", "wizard.py", "popup_logic.py", "settings_dialog.py", "status_dock.py",
                "plugin.py", "suite_settings_tab.py", "classify_tab.py", "review_tab.py",
                "facility_review_tab.py", "data_tab.py", "datafolder_tab.py", "dsswise_tab.py",
                "extras_tab.py", "extras290_tab.py", "rasimport_tab.py", "suite_tab.py",
                "ui_check_panel.py", "constants.py", "streamstats_dialog.py",
                # 0.18.19: the Screening window's tab files
                "settings_tab.py", "results_tab.py", "dialog_consts.py")
HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z])")


def check_window_colours(problems):
    """No #rrggbb in window code outside tokens.py (the shared window files are checked in
    DamSafety_Core/ui; tokens.py is the one place a window colour is written)."""
    ui = os.path.join(ROOT, CORE, "ui")
    files = [os.path.join(ui, f) for f in os.listdir(ui)
             if f.endswith(".py") and f not in ("tokens.py", "suite_styles.py")]
    for plugin in PLUGINS:
        for f in WINDOW_FILES:
            files.append(os.path.join(ROOT, plugin, f))
    for path in files:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                code = line.split("  #", 1)[0] if not line.lstrip().startswith("#") else ""
                if HEX_RE.search(code):
                    _fail(problems, "{}:{}: colour literal in window code - use tokens.py".format(
                        os.path.relpath(path, ROOT), n))


SUITE_MENU = "Dam safety"
_MENU_RE = re.compile(r"""(?:addPluginToMenu\(\s*|^\s*MENU(?:_NAME)?\s*=\s*)(["'])([^"']*)\1""", re.M)


def menu_problems(root=None):
    """Every DamSafety plugin puts its entries in the one Plugins > Dam safety menu (the
    2026-10-13 window plan, change 4: six menus became one; Hazard Lite and PMP were still in
    menus of their own on 2026-11-23). QGIS ignores the "&" when it matches a menu name."""
    root = root or ROOT
    out = []
    for plugin in sorted(os.listdir(root)):
        folder = os.path.join(root, plugin)
        if not plugin.startswith("DamSafety_") or not os.path.isdir(folder):
            continue
        for dirpath, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in ("tests", "__pycache__")]
            for f in files:
                if not f.endswith(".py"):
                    continue
                path = os.path.join(dirpath, f)
                text = _read(path)
                for m in _MENU_RE.finditer(text):
                    if m.group(2).replace("&", "") != SUITE_MENU:
                        out.append("{}:{}: menu \"{}\" - use the one \"{}\" menu".format(
                            os.path.relpath(path, root), text.count("\n", 0, m.start()) + 1,
                            m.group(2), SUITE_MENU))
    return out


def check_one_menu(problems):
    for p in menu_problems():
        _fail(problems, p)


def check_message_box_checks(problems):
    """2026-11-08 (docs/gui-grammar.md "Checks: CheckPanel, never a message box"): no
    QMessageBox.warning / .critical inside a run handler of a window file. The rule and its
    file list live in tools/gui_lint.py (lifted out with ast: importing gui_lint boots QGIS);
    tools/test_gui_lint.py tests the rule itself."""
    import ast
    import types
    src = _read(os.path.join(ROOT, "tools", "gui_lint.py"))
    tree = ast.parse(src)
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "message_boxes_in_run_handlers")
            or (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id in ("RUN_HANDLER_RE", "MESSAGE_BOX_KINDS", "LINT_WINDOW_FILES"))]
    mod = types.ModuleType("gui_lint_rule")
    mod.re = re
    exec(compile(ast.Module(body=keep, type_ignores=[]), "gui_lint.py", "exec"), mod.__dict__)
    for plugin in PLUGINS:
        for f in mod.LINT_WINDOW_FILES:
            path = os.path.join(ROOT, plugin, f)
            if not os.path.isfile(path):
                continue
            for fn, kind, line in mod.message_boxes_in_run_handlers(_read(path), path):
                _fail(problems, "{}/{}:{}: QMessageBox.{} inside the run handler {}() - a check "
                                "belongs in the CheckPanel (docs/gui-grammar.md)".format(
                                    plugin, f, line, kind, fn))


def check_versions(problems):
    ver_re = re.compile(r"^\d+\.\d+\.\d+")
    for plugin in PLUGINS:
        meta = os.path.join(ROOT, plugin, "metadata.txt")
        if not os.path.isfile(meta):
            _fail(problems, "{}: metadata.txt missing".format(plugin))
            continue
        with open(meta, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^version=(.+)$", text, re.M)
        if not m or not ver_re.match(m.group(1).strip()):
            _fail(problems, "{}: metadata.txt version not x.y.z".format(plugin))
        # a merge can leave a second version= / changelog= line behind: QGIS and
        # configparser (strict) refuse the file (DuplicateOptionError)
        for key in ("version", "changelog"):
            n = len(re.findall(r"^{}=".format(key), text, re.M))
            if n > 1:
                _fail(problems, "{}: metadata.txt has {} '{}=' lines (one only; older "
                      "entries go indented under changelog=)".format(plugin, n, key))


# ------------------------------------------------------------ version bookkeeping ----------
def _ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", (v or "").split("-")[0])[:4])


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def metadata_version(text):
    m = re.search(r"^version=\s*(\S+)", text or "", re.M)
    return m.group(1).strip() if m else None


def release_dict(text):
    """RELEASE = {...} of a damsuite versions.py text ({} when absent)."""
    m = re.search(r"^RELEASE\s*=\s*(\{[^}]*\})", text or "", re.M)
    if not m:
        return {}
    import ast
    try:
        return dict(ast.literal_eval(m.group(1)))
    except Exception:
        return {}


def plugin_folders(text):
    """PLUGINS = {key: folder} of a damsuite versions.py text."""
    m = re.search(r"^PLUGINS\s*=\s*(\{[^}]*\})", text or "", re.M)
    if not m:
        return {}
    import ast
    try:
        return dict(ast.literal_eval(m.group(1)))
    except Exception:
        return {}


def changelog_versions(text):
    """The versions of a metadata.txt changelog= section ("changelog=3.10.53 (...", "    2.18.54
    - ...", "    3.10.52 (..."), in order."""
    out, inside = [], False
    for line in (text or "").splitlines():
        if line.startswith("changelog="):
            inside = True
            line = line[len("changelog="):]
            if not line.strip():
                continue
            line = "    " + line
        elif inside and line and not line[0].isspace():
            break
        if inside:
            m = re.match(r"^\s{2,}(\d+\.\d+\.\d+)\s*[-(]", line)
            if m:
                out.append(m.group(1))
    return out


def changelog_md_entries(text):
    """{"## section"} and the bold titles of the bullets of docs/CHANGELOG.md. A title is keyed
    by the part before its first colon or " (" (the plugin versions), so rewording the summary or
    the note in brackets is not a dropped entry; a title with neither is keyed whole."""
    out = set()
    for line in (text or "").splitlines():
        if line.startswith("## "):
            out.add(line.strip())
        m = re.match(r"^- \*\*(.+?)\*\*", line)
        if m:
            out.add(re.split(r":| \(", m.group(1), maxsplit=1)[0].strip())
    return out


def check_version_bookkeeping(problems, root=None):
    """RELEASE == metadata.txt version for each plugin it names (the one versions.py, in the
    Core); Hazard constants.PLUGIN_VERSION and README.txt line == its metadata.txt."""
    root = root or ROOT
    shared = os.path.join(root, CORE_VERSIONS)
    if not os.path.isfile(shared):
        _fail(problems, CORE_VERSIONS + " missing")
        return
    master = _read(shared)
    rel, folders = release_dict(master), plugin_folders(master)
    if not rel:
        _fail(problems, CORE_VERSIONS + ": no RELEASE dict")
    for key, ver in sorted(rel.items()):
        folder = folders.get(key)
        meta = os.path.join(root, folder or "", "metadata.txt")
        if not folder or not os.path.isfile(meta):
            _fail(problems, "RELEASE[{!r}]: no plugin folder / metadata.txt".format(key))
            continue
        mv = metadata_version(_read(meta))
        if mv != ver:
            _fail(problems, "RELEASE[{!r}] = {} but {}/metadata.txt version={} (bump both)"
                  .format(key, ver, folder, mv))
    hz = os.path.join(root, "DamSafety_Hazard")
    if os.path.isdir(hz):
        mv = metadata_version(_read(os.path.join(hz, "metadata.txt")))
        const = os.path.join(hz, "constants.py")
        if os.path.isfile(const):
            m = re.search(r'^PLUGIN_VERSION\s*=\s*["\']([^"\']+)', _read(const), re.M)
            if not m or m.group(1) != mv:
                _fail(problems, "DamSafety_Hazard/constants.py PLUGIN_VERSION {} != metadata.txt "
                                "{}".format(m.group(1) if m else None, mv))
        readme = os.path.join(hz, "README.txt")
        if os.path.isfile(readme):
            m = re.search(r"- Version (\S+)", _read(readme).split("\n", 1)[0])
            if m and m.group(1) != mv:
                _fail(problems, "DamSafety_Hazard/README.txt says Version {} but metadata.txt "
                                "{}".format(m.group(1), mv))
    for plugin in PLUGINS:
        meta = os.path.join(root, plugin, "metadata.txt")
        if os.path.isfile(meta):
            text = _read(meta)
            cv = changelog_versions(text)
            mv = metadata_version(text)
            if cv and mv and _ver_tuple(cv[0]) > _ver_tuple(mv):
                _fail(problems, "{}: changelog's newest entry {} is above version={}".format(
                    plugin, cv[0], mv))


def _git_show(root, ref, rel):
    try:
        r = subprocess.run(["git", "show", "{}:{}".format(ref, rel)], cwd=root,
                           capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    return r.stdout if r.returncode == 0 else None


def base_ref(root=None):
    """The base to compare with: CI_BASE_REF, else origin/main; None when it is not there."""
    root = root or ROOT
    ref = os.environ.get("CI_BASE_REF") or "origin/main"
    try:
        r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                           cwd=root, capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    return ref if r.returncode == 0 else None


def check_against_base(problems, root=None, ref=None):
    """No plugin version lower than on the base branch; no changelog entry of the base dropped
    (metadata.txt changelog= versions, docs/CHANGELOG.md bullet titles and sections)."""
    root = root or ROOT
    ref = ref or base_ref(root)
    if not ref:
        print("  base branch (CI_BASE_REF / origin/main) not available; skipping version and "
              "changelog comparison (git fetch origin main)")
        return
    print("  comparing with " + ref)
    for plugin in PLUGINS:
        rel = plugin + "/metadata.txt"
        old = _git_show(root, ref, rel)
        path = os.path.join(root, rel)
        if old is None or not os.path.isfile(path):
            continue
        new = _read(path)
        ov, nv = metadata_version(old), metadata_version(new)
        if ov and nv and _ver_tuple(nv) < _ver_tuple(ov):
            _fail(problems, "{}: version {} is lower than {} on {} (versions only go up; "
                            "renumber above it)".format(plugin, nv, ov, ref))
        gone = [v for v in changelog_versions(old) if v not in set(changelog_versions(new))]
        if gone:
            _fail(problems, "{}: changelog entries on {} are missing: {}".format(
                plugin, ref, ", ".join(gone[:8]) + (" ..." if len(gone) > 8 else "")))
    # the base may still carry versions.py at its pre-Core path (shared/damsuite/)
    old = _git_show(root, ref, CORE_VERSIONS.replace(os.sep, "/"))
    if old is None:
        old = _git_show(root, ref, "shared/damsuite/versions.py")
    new_path = os.path.join(root, CORE_VERSIONS)
    if old is not None and os.path.isfile(new_path):
        orel = release_dict(old)
        nrel = release_dict(_read(new_path))
        for k, v in sorted(orel.items()):
            if k in nrel and _ver_tuple(nrel[k]) < _ver_tuple(v):
                _fail(problems, "damsuite RELEASE[{!r}] {} is lower than {} on {}".format(
                    k, nrel[k], v, ref))
    old = _git_show(root, ref, "docs/CHANGELOG.md")
    path = os.path.join(root, "docs", "CHANGELOG.md")
    if old is not None and os.path.isfile(path):
        gone = sorted(changelog_md_entries(old) - changelog_md_entries(_read(path)))
        if gone:
            _fail(problems, "docs/CHANGELOG.md: {} entr(ies) on {} are missing or retitled: {}"
                  .format(len(gone), ref, "; ".join(g[:70] for g in gone[:5])))


VERSIONED = PLUGINS + (CORE,)
# files in a plugin folder that are not what a user runs: the version book itself, the plugin's
# own notes, and the hash manifests tools write from the other files
NOT_SHIPPED_CODE = ("metadata.txt", "README.txt", "FILES.json")


def _release_blanked(text):
    """A damsuite versions.py text with its RELEASE dict emptied."""
    return re.sub(r"^RELEASE\s*=\s*\{[^}]*\}", "RELEASE = {}", text or "", flags=re.M)


def changed_files(root, ref):
    """(base, [tracked files that differ between the working tree and base]): base is the merge
    base of ref and HEAD, or ref itself where git cannot find one (CI's shallow clone, where HEAD
    is the merge with ref). (None, []) when git cannot say."""
    def run(*args):
        try:
            r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                               timeout=120)
        except Exception:
            return None
        return r.stdout if r.returncode == 0 else None
    base = (run("merge-base", ref, "HEAD") or "").strip() or ref
    out = run("diff", "--name-only", "--no-renames", "-z", base, "--")
    if out is None:
        return None, []
    return base, [f for f in out.split("\0") if f]


def is_shipped_code(rel):
    """Whether a file of a plugin folder (posix path from the repository root) is part of what the
    plugin does: not its tests, its notes, or the files tools/ write from the others."""
    parts = rel.split("/")
    name = parts[-1]
    return not ("tests" in parts[1:-1] or "__pycache__" in parts or name in NOT_SHIPPED_CODE
                or name.endswith((".md", ".pyc")))


def code_version_problems(root, base, changed):
    """One problem per plugin whose shipped files are in `changed` while its metadata.txt
    version= is what it was at `base`. The Core's damsuite/versions.py does not count when only
    its RELEASE dict moved (another plugin's bump)."""
    out = []
    for plugin in VERSIONED:
        files = sorted(f for f in changed if f.startswith(plugin + "/") and is_shipped_code(f))
        vrel = CORE_VERSIONS.replace(os.sep, "/")
        if vrel in files:
            new = os.path.join(root, CORE_VERSIONS)
            if os.path.isfile(new) and _release_blanked(_git_show(root, base, vrel)) == \
                    _release_blanked(_read(new)):
                files.remove(vrel)
        if not files:
            continue
        old = _git_show(root, base, plugin + "/metadata.txt")
        path = os.path.join(root, plugin, "metadata.txt")
        if old is None or not os.path.isfile(path):
            continue                                     # a new plugin, or one being removed
        ov, nv = metadata_version(old), metadata_version(_read(path))
        if ov and ov == nv:
            out.append("{}: {} file(s) changed ({}{}) but metadata.txt is still version={} "
                       "(a change ships under a new version: bump it, add the changelog= entry "
                       "and the docs/CHANGELOG.md line)".format(
                           plugin, len(files), ", ".join(files[:3]),
                           " ..." if len(files) > 3 else "", nv))
    return out


def check_code_needs_version(problems, root=None, ref=None):
    """Against the base: a plugin whose shipped files changed has a new metadata.txt version."""
    root = root or ROOT
    ref = ref or base_ref(root)
    if not ref:
        print("  base branch (CI_BASE_REF / origin/main) not available; skipping the code and "
              "version comparison (git fetch origin main)")
        return
    base, changed = changed_files(root, ref)
    if base is None:
        print("  git could not compare with {}; skipping the code and version comparison"
              .format(ref))
        return
    for p in code_version_problems(root, base, changed):
        _fail(problems, p)


def check_compile(problems):
    import py_compile
    n = 0
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for fn in files:
            if fn.endswith(".py"):
                try:
                    py_compile.compile(os.path.join(base, fn), doraise=True)
                    n += 1
                except py_compile.PyCompileError as e:
                    _fail(problems, "syntax error: " + str(e).splitlines()[-1])
    print("  compiled {} .py files".format(n))


def check_fork_parity(problems):
    """Safety core identical across the DamSafety and nd_hazard forks — only when both are
    checked out (separate repos), otherwise a graceful skip."""
    import check_fork_parity as cfp
    nd = os.environ.get("ND_HAZARD_ROOT", "/home/user/nd_hazard")
    if not os.path.isdir(nd):
        print("  nd_hazard checkout not present; skipping cross-fork parity (set ND_HAZARD_ROOT)")
        return
    for p in cfp.check(nd):
        _fail(problems, "fork parity: " + p)


def check_zone_colours(problems):
    """REG_05.2026 Fig. 5.1 / 5.2 danger-zone colours in every copy (text check, no QGIS)."""
    import importlib.util
    path = os.path.join(ROOT, "DamSafety_Hazard", "tests", "test_zone_colors_reg05.py")
    spec = importlib.util.spec_from_file_location("_zone_colours", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for p in mod.check_text(ROOT):
        _fail(problems, "zone colours: " + p)


def check_golden(problems):
    try:
        import numpy  # noqa: F401
    except Exception:
        print("  numpy not available; skipping golden baseline (run it in the suites job)")
        return
    sys.path.insert(0, ROOT)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from nd_breach_runner.tests.test_golden_baseline import \
            golden_builtin_engine_regulatory_numbers as g
        g()
    except Exception as e:
        _fail(problems, "golden baseline: {}: {}".format(type(e).__name__, e))


# ---- Qt6 enum hygiene -------------------------------------------------------
# PyQt6 / QGIS 4.x removed unscoped enum members from the class namespace, and QgsField no
# longer accepts a bare int / QVariant type. These exact unscoped spellings raise
# AttributeError / TypeError on Qt6 (they bit us in #131 and #134, and the lone911 NAIP clip).
# The scoped form (Class.EnumType.Member) and the compat constants (FT_*, WKB_*, ...) do NOT
# match these patterns, so ported code passes. compat modules, the qgis_mock test doubles and
# this gate's own files are skipped; an intentional Qt5-fallback line can carry "# qt6-ok".
_QT6_FORBIDDEN = [
    ("QImage unscoped format (use QImage.Format.Format_*)",
     re.compile(r"\bQImage\.Format_[A-Za-z0-9_]+")),
    ("QIODevice unscoped open mode (use QIODevice.OpenModeFlag.*)",
     re.compile(r"\bQIODevice\.(?:ReadOnly|WriteOnly|ReadWrite|Append|Truncate|Text|Unbuffered"
                r"|NewOnly|ExistingOnly)\b")),
    ("QPainter unscoped render hint (use QPainter.RenderHint.*)",
     re.compile(r"\bQPainter\.(?:Antialiasing|TextAntialiasing|SmoothPixmapTransform"
                r"|HighQualityAntialiasing|LosslessImageRendering|NonCosmeticDefaultPen"
                r"|VerticalSubpixelPositioning)\b")),
    ("QPainter unscoped composition mode (use QPainter.CompositionMode.*)",
     re.compile(r"\bQPainter\.CompositionMode_[A-Za-z0-9_]+")),
    ("QNetworkRequest unscoped attribute (use QNetworkRequest.Attribute.*)",
     re.compile(r"\bQNetworkRequest\.(?!Attribute\b)[A-Z][A-Za-z0-9_]*Attribute\b")),
    ("QNetworkReply unscoped error (use QNetworkReply.NetworkError.*)",
     re.compile(r"\bQNetworkReply\.(?!NetworkError\b)[A-Za-z]+Error\b")),
    ("Qt unscoped item-data role (use Qt.ItemDataRole.*)",
     re.compile(r"\bQt\.(?:UserRole|DisplayRole|EditRole|DecorationRole|ToolTipRole"
                r"|CheckStateRole|BackgroundRole|ForegroundRole|FontRole|TextAlignmentRole"
                r"|SizeHintRole|WhatsThisRole|StatusTipRole|InitialSortOrderRole)\b")),
    ("QgsField with a bare-int type (use a QMetaType.Type or compat FT_*)",
     re.compile(r"\bQgsField\(\s*[^,()]+,\s*\d+\s*[),]")),
    ("QgsField with a QVariant type (use a QMetaType.Type or compat FT_*)",
     re.compile(r"\bQgsField\([^,()]+,\s*QVariant\.")),
]
_QT6_SKIP_FILES = {"compat.py", "qtcompat.py", "ci_checks.py", "test_ci_checks.py"}


def _mask_strings_comments(src):
    """src with every string/comment token blanked to spaces (line structure preserved) so the
    regexes see only code, not prose in a docstring or comment. On any tokenize error (e.g. a
    Python 2 file) the source is returned unchanged."""
    import io
    import tokenize
    lines = src.split("\n")
    fstring = tuple(getattr(tokenize, n) for n in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END")
                    if hasattr(tokenize, n))
    blank_types = (tokenize.STRING, tokenize.COMMENT) + fstring
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:
        return src
    for t in toks:
        if t.type not in blank_types:
            continue
        (sr, sc), (er, ec) = t.start, t.end
        sr, er = sr - 1, er - 1
        if sr == er:
            lines[sr] = lines[sr][:sc] + " " * (ec - sc) + lines[sr][ec:]
        else:
            lines[sr] = lines[sr][:sc] + " " * (len(lines[sr]) - sc)
            for r in range(sr + 1, er):
                lines[r] = " " * len(lines[r])
            lines[er] = " " * ec + lines[er][ec:]
    return "\n".join(lines)


def scan_qt6_enums(root):
    """[(rel_path, line_no, label, text)] of unscoped Qt6-broken enum spellings under root.
    Strings/comments are masked (prose that merely names a Qt5 spelling is not a hit), and a line
    guarded by hasattr(...) or carrying '# qt6-ok' is a deliberate Qt5 fallback and is skipped."""
    hits = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "qgis_mock")]
        for fn in files:
            if not fn.endswith(".py") or fn in _QT6_SKIP_FILES:
                continue
            path = os.path.join(base, fn)
            try:
                with open(path, encoding="utf-8") as f:
                    src = f.read()
            except Exception:
                continue
            raw = src.split("\n")
            code = _mask_strings_comments(src).split("\n")
            for i, line in enumerate(code, 1):
                if "hasattr(" in raw[i - 1] or "# qt6-ok" in raw[i - 1]:
                    continue
                for label, rx in _QT6_FORBIDDEN:
                    if rx.search(line):
                        hits.append((os.path.relpath(path, root), i, label, raw[i - 1].strip()))
    return hits


def check_qt6_enums(problems, root=None):
    for rel, i, label, text in scan_qt6_enums(root or ROOT):
        _fail(problems, "qt6 enums: {}:{}: {} -> {}".format(rel, i, label, text))


def check_qt6_metadata(problems, root=None):
    """Every plugin metadata.txt declares supportsQt6=True and a qgisMaximumVersion of 4.99 or
    later (the suite convention). Without them QGIS 4 treats the plugin as QGIS 3 only (a missing
    maximum is capped at <minimum major>.99), and a maximum such as 4.0 still hides it on QGIS 4.2;
    PMP's own tests/test_qt6.py runs in no CI job, so this is the check that notices."""
    root = root or ROOT
    for plugin in PLUGINS:
        meta = os.path.join(root, plugin, "metadata.txt")
        if not os.path.isfile(meta):
            continue                    # check_versions reports a missing metadata.txt
        text = _read(meta)
        m = re.search(r"^supportsQt6\s*=\s*(.*)$", text, re.M)
        if not m or m.group(1).strip().lower() != "true":
            _fail(problems, "{}: metadata.txt needs supportsQt6=True (QGIS 4 / Qt6)".format(plugin))
        m = re.search(r"^qgisMaximumVersion\s*=\s*(.*)$", text, re.M)
        if not m or _ver_tuple(m.group(1).strip())[:2] < (4, 99):
            _fail(problems, "{}: metadata.txt qgisMaximumVersion={} (needs 4.99 or later)".format(
                plugin, m.group(1).strip() if m else None))


# ------------------------------------------------------------ merge debris ----------------
MARKER_EXTS = (".py", ".txt", ".md", ".json", ".ui", ".qml", ".yml", ".yaml", ".cfg", ".ini",
               ".toml", ".sh", ".csv", ".html", ".qrc", ".spec")


MARKER_RE = re.compile(r"^(<<<<<<<|=======$|>>>>>>>)")


def scan_merge_markers(root=None):
    """(rel, line_no, line) for every line matching MARKER_RE in a tracked text file: a line
    starting with seven '<' or '>', or exactly seven '=' (git's separator; a longer or
    shorter '=' rule such as README.txt's title underline is not one). A
    stacked-branch merge left these in docs/CHANGELOG.md, DamSafety_Hazard/README.txt and
    versions.py on main (2026-10-28); compile only catches the .py ones, and README.txt's first
    line was a marker, so the README version check above silently read nothing."""
    root = root or ROOT
    try:
        r = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True,
                           timeout=60)
        files = r.stdout.splitlines() if r.returncode == 0 else []
    except Exception:
        files = []
    if not files:
        files = [os.path.relpath(os.path.join(d, f), root)
                 for d, _, fs in os.walk(root) if "/.git" not in d for f in fs]
    out = []
    for rel in files:
        if not rel.lower().endswith(MARKER_EXTS):
            continue
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if MARKER_RE.match(line.rstrip("\r\n")):
                        out.append((rel, i, line.rstrip()[:80]))
        except OSError:
            continue
    return out


def check_merge_markers(problems, root=None):
    root = root or ROOT
    for rel, i, line in scan_merge_markers(root):
        _fail(problems, "merge-conflict marker: {}:{}: {}".format(rel, i, line))
    path = os.path.join(root, CORE_VERSIONS)
    if os.path.isfile(path):
        n = len(re.findall(r"^RELEASE\s*=", _read(path), re.M))
        if n > 1:
            _fail(problems, "{}: {} 'RELEASE =' lines (one only; a merge left the "
                            "others)".format(CORE_VERSIONS, n))


MULTILINE_KEYS = ("changelog", "description", "about")


def metadata_continuations(text):
    """[(line_no, key, line)] of indented continuation lines under a metadata.txt key other
    than MULTILINE_KEYS (a translated 'about[de]' counts as 'about'). configparser joins such a
    line to the key's value."""
    out, key = [], None
    for i, line in enumerate((text or "").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith(("#", ";")):
            continue
        if line[:1] in (" ", "\t"):
            if key is not None and key.split("[", 1)[0].strip().lower() not in MULTILINE_KEYS:
                out.append((i, key, line.strip()[:80]))
            continue
        if line.startswith("["):
            key = None
            continue
        m = re.match(r"^([^=:]+)[=:]", line)
        key = m.group(1).strip() if m else None
    return out


def metadata_read_errors(text):
    """[message] of what QGIS's own read (qgis.utils / the Plugin Manager:
    configparser.ConfigParser(), strict, BasicInterpolation) cannot get from metadata.txt."""
    import configparser
    cp = configparser.ConfigParser()
    try:
        cp.read_string(text or "")
    except configparser.Error as e:
        return ["not readable: {}".format(str(e).splitlines()[0][:160])]
    out = []
    for sec in cp.sections():
        for opt in cp.options(sec):
            try:
                cp.get(sec, opt)
            except configparser.Error as e:
                out.append("[{}] {}: {} (write a percent sign as %%)".format(
                    sec, opt, type(e).__name__))
    return out


def check_metadata_format(problems, root=None):
    root = root or ROOT
    # the Core too: its changelog once held a bare %LOCALAPPDATA%, which QGIS cannot read and which
    # stopped the v2026.11.27.2 release at plugins.xml (tools/make_plugins_xml.py reads it the same way)
    for plugin in PLUGINS + (CORE,):
        meta = os.path.join(root, plugin, "metadata.txt")
        if not os.path.isfile(meta):
            continue
        text = _read(meta)
        for msg in metadata_read_errors(text):
            _fail(problems, "{}/metadata.txt: {}".format(plugin, msg))
        for i, key, line in metadata_continuations(text):
            _fail(problems, "{}/metadata.txt:{}: indented line after {}= joins its value "
                            "(only changelog / description / about continue): {}".format(
                                plugin, i, key, line))
    const = os.path.join(root, "DamSafety_Hazard", "constants.py")
    if os.path.isfile(const):
        n = len(re.findall(r"^PLUGIN_VERSION\s*=", _read(const), re.M))
        if n > 1:
            _fail(problems, "DamSafety_Hazard/constants.py: {} PLUGIN_VERSION lines (one "
                            "only)".format(n))


def main():
    problems = []
    for name, fn in (("no vendored copy (DamSafety Core)", check_no_vendored_copy),
                     ("one Boann copy (DamSafety Core)", check_one_boann),
                     ("Boann names no other model", check_boann_names),
                     ("one damsuite_core copy (DamSafety Core)", check_one_damsuite_core),
                     ("versions", check_versions),
                     ("version bookkeeping", check_version_bookkeeping),
                     ("versions and changelogs vs main", check_against_base),
                     ("code changes carry a version vs main", check_code_needs_version),
                     ("cross-plugin identical", check_cross_plugin_identical),
                     ("window colours", check_window_colours),
                     ("message-box checks in run handlers", check_message_box_checks),
                     ("one Plugins menu", check_one_menu),
                     ("zone colours (REG_05.2026)", check_zone_colours),
                     ("fork parity", check_fork_parity),
                     ("qt6 enums", check_qt6_enums),
                     ("qt6 metadata", check_qt6_metadata),
                     ("mac LISFLOOD patch vs the Runner's patcher", check_mac_lisflood_patch),
                     ("merge-conflict markers", check_merge_markers),
                     ("metadata format", check_metadata_format),
                     ("compile", check_compile), ("golden baseline", check_golden)):
        print("[ci] " + name)
        try:
            fn(problems)
        except Exception as e:      # a check itself blew up
            _fail(problems, "{} check errored: {}: {}".format(name, type(e).__name__, e))
    if problems:
        print("\nFAILED ({} problem(s)):".format(len(problems)))
        for p in problems:
            print("  - " + p)
        return 1
    print("\nAll fast checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
