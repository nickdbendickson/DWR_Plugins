# DamSafety Core

The shared library of the DamSafety plugins. Install it **first**: every other DamSafety plugin
lists it in `plugin_dependencies` and imports its code. It adds nothing to the menus but one
*About* entry and the suite-wide windows under *Plugins → Dam safety* (Dam suite home, Shared
defaults, suite settings).

## What is in it

| Folder | What it holds |
|---|---|
| `damsuite/` | The one copy of the code the plugins share: dam records, the REG_05.2026 Fig. 5.1 / 5.2 curve table (`tm11_curves.py`), the suite settings file, the offline data pack reader, builder and check, the pre-solve gate, units, vertical datums, and the version book (`versions.py`) that each plugin checks at start-up. `FILES.json` is its sha256 manifest. |
| `boann/hydro/` | **Boann**, the suite's 2-D flood engine (ACC local inertial, NIT sub-grid local inertial, FV1 / FV2 / DG2 shock-capturing, quadtree variants) on the Apple GPU (Metal), OpenCL or the CPU. The Runner and Screening run it from here. See [boann/hydro/README.md](boann/hydro/README.md). |
| `boann/grid/` | BoannGrid, the terrain conditioner: depression fill, flow routing, road and culvert crossings, crest lines. See [boann/grid/README.md](boann/grid/README.md). |
| `ui/` | The shared window files (tokens, widgets, tool dialog, suite home, suite settings, layer styles). |
| `defaults.json` | The suite's shared starting values (sunny-day pool, PMF breach volume, failure mode, breach method, Manning's n 0.05). Do not edit this copy; change your own in *Plugins → Dam safety → Shared defaults*, which writes `~/DamSafety/defaults.json`. |
| `damsuite_core/` | A vendored copy of **damsuite-core** ([nickdbendickson/damsuite-core](https://github.com/nickdbendickson/damsuite-core)), the suite's QGIS-free Python core: the screening science and chain steps, hazard charts, review and install helpers. `FILES.json` names the damsuite-core commit and version it came from and the sha256 of each file. Do not edit it here (see *Updating damsuite-core* below). The top-level name `damsuite_core` is this copy. |
| `alias.py` | Makes each plugin's `damsuite/` and `ui/` shim the same module objects as Core's, so no two plugins can disagree. |

## Boann on this computer

A release's Core zip carries Boann's CPU libraries for Windows x64, Linux x64 and macOS (Apple
silicon and Intel) under `boann/hydro/prebuilt/<platform>/`. Without them (a zip built from a
checkout) the first run compiles the CPU library once with `c++`, `clang++` or `g++` (on Windows
MinGW-w64 `g++`). On a Mac with Apple silicon Boann uses the Metal GPU with nothing to install.
On Windows with an Intel Arc, ACC, FV1, FV2, DG2 and sub-grid FV run on the Arc through OpenCL.
`DAMSAFETY_MF_BACKEND=metal|opencl|cpu` forces a back end, and `DAMSAFETY_MF_PRECISION=single|double`
the precision (an Apple GPU has no double). Boann also runs on its own:
`python3 -m boann.hydro --help` from this folder, and `boann init --preset everyday|final|screen`
writes a starting case file.

## Changing Core

A change to `damsuite/*.py` needs `python3 tools/damsuite_files.py` (regenerates `FILES.json`) and
a version bump in `metadata.txt` plus `docs/CHANGELOG.md`; a plugin version bump also updates
`damsuite/versions.py`. `python3 tools/ci_checks.py` runs the same checks as CI's `fast-checks`.
Tests: `DamSafety_Core/tests/`.

## Boann's license

Boann (`boann/`) is proprietary software and is not under the GPL that covers the rest of this
plugin. Its terms are in [BOANN_LICENSE.txt](BOANN_LICENSE.txt): all rights reserved, and no use,
copying, modification or distribution without the copyright holder's written permission. The
repository's `LICENSE` says the same. `tools/ci_checks.py` ("one Boann copy") fails when either
notice is missing.

## Updating Boann

`boann/` is a copy of the `boann` package of one commit of the boann repository
([nickdbendickson/boann](https://github.com/nickdbendickson/boann)), unedited. Boann is changed
there, with its own tests and version, and copied here. To move to another commit, with a clone
of boann next to this repo:

    git -C ../boann fetch
    python3 tools/boann_files.py --vendor ../boann --commit <sha>
    python3 tools/ci_checks.py

`--vendor` takes the files from the commit itself (`git archive`), checks each against that
commit's `FILES.json`, replaces `boann/` (build output under `prebuilt/` is left alone) and writes
`BOANN.lock` at the repository root: the commit, Boann's version and the sha256 of `FILES.json`.
Then bring the matching `DamSafety_Runner/tests/test_boann_*.py` up to date with boann's `tests/`,
bump Core's version and changelog, and bump the Runner and Screening when a result or a message of
theirs changes. CI (`tools/ci_checks.py`, "one Boann copy") fails when the copy is not the one
`BOANN.lock` names, so a change made here instead of in boann does not pass.

## Updating damsuite-core

`damsuite_core/` is a copy of the `damsuite_core` package of one damsuite-core commit, unedited
(no tests, no docs). To move to another commit, with a clone of damsuite-core next to this repo:

    git -C ../damsuite-core fetch
    python3 tools/damsuite_core_files.py --vendor ../damsuite-core --commit <sha>
    python3 tools/ci_checks.py

`--vendor` takes the files from the commit itself (`git archive`), not from the clone's working
tree, replaces `damsuite_core/` and rewrites `FILES.json` (repo, commit, version, sha256 of each
file). Then bump Core's version and changelog as for any Core change, and run the Screening tests
(`python3 DamSafety_Screening/tests/run_all.py`). CI (`tools/ci_checks.py`, "one damsuite_core
copy") fails when a vendored file was edited by hand, when one of damsuite-core's byte copies of a
`damsuite/` file (zipsafe, gdalsafe, nodata_sample, suitegpkg, tm11_curves) no longer equals
Core's, or when a Screening `core/` file that should be a shim onto
`damsuite_core/screening/science/` is not. A fix to one of those science files is made in
damsuite-core (or in the plugin first, then synced there) and comes here by re-vendoring.
