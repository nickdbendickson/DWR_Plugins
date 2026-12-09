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
| `alias.py` | Makes each plugin's `damsuite/` and `ui/` shim the same module objects as Core's, so no two plugins can disagree. |

## Boann on this computer

A release's Core zip carries Boann's CPU libraries for Windows x64, Linux x64 and macOS (Apple
silicon and Intel) under `boann/hydro/prebuilt/<platform>/`. Without them (a zip built from a
checkout) the first run compiles the CPU library once with `c++`, `clang++` or `g++` (on Windows
MinGW-w64 `g++`). On a Mac with Apple silicon Boann uses the Metal GPU with nothing to install.
`DAMSAFETY_MF_BACKEND=metal|opencl|cpu` forces a back end. Boann also runs on its own:
`python3 -m boann.hydro --help` from this folder, and `boann init --preset everyday|final|screen`
writes a starting case file.

## Changing Core

A change to `damsuite/*.py` needs `python3 tools/damsuite_files.py` (regenerates `FILES.json`) and
a version bump in `metadata.txt` plus `docs/CHANGELOG.md`; a plugin version bump also updates
`damsuite/versions.py`. `python3 tools/ci_checks.py` runs the same checks as CI's `fast-checks`.
Tests: `DamSafety_Core/tests/`.
