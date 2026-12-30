# DamSafety plugins for QGIS

Eight QGIS plugins (QGIS 3.28 LTR and later, QGIS 4 / Qt6 included) for dam-break hazard
classification under the North Dakota Dam Safety Standards (REG_05.2026) and USBR ACER TM 11.
They install separately and work together through a shared suite data folder.

**First time? The short way** (the rest is under *Installing* and *First run* below):

1. Install QGIS: the LTR from [qgis.org/download](https://qgis.org/download/) on Windows or a Mac,
   or `sudo apt install qgis` (Ubuntu / Debian; the qgis.org repository has the newer LTR).
2. Download the plugin zips of the [latest release](https://github.com/nickdbendickson/DWR_Plugins/releases/latest)
   (route 4: nothing to compile) and, in QGIS, *Plugins → Manage and Install Plugins… → Install from
   ZIP* each one, **DamSafety Core first**, then Setup, Data, Runner and Hazard.
3. *Plugins → Dam safety → Start here…*: pick the offline pack folder.

**Until the next release:** the newest published release is
[v2026.12.15](https://github.com/nickdbendickson/DWR_Plugins/releases/tag/v2026.12.15)
(Core 1.24.0, Setup 1.6.0, Data 1.11.6, Runner 3.170.0, Boann 14.11.3). It has *Try the sample dam…*
and *Build an offline pack…* on *Start here…*, *Run now* in the dam wizard, and the Dams-folder
default. `main` is ahead of that zip by the Windows settings-lock retry (Core 1.25.0 / Runner 3.171.0;
no flood result or tool change) and the HEC-RAS run-driver fix.

| Plugin | Folder | What it does |
|---|---|---|
| DamSafety Setup | `DamSafety_Setup` | Start here for the DamSafety plugins: choose the suite data folder, then continue in DamSafety Runner's dam wizard. Also the suite setup / status window and the status dock. |
| DamSafety Data | `DamSafety_Data` | Keeps an offline copy of North Dakota structure and building-footprint data on this computer and downloads new versions when the sources change; builds the suite's offline pack and downloads NAIP imagery per dam. |
| DamSafety Runner | `DamSafety_Runner` | Popup window and Processing tools for dam breach flood modelling with Boann (the suite's own flood engine and the default; CPU, Apple Metal or OpenCL GPU), with LISFLOOD-FP, ANUGA and a HEC-RAS 2D package as alternatives: sunny-day and PMF scenarios with incremental results, sensitivity, cascades, nested grids, probabilistic outputs, outlet works, consequences, animation, a submittal report, a run manifest and ND Section 5.2 hazard classification with the ACER TM 11 charts. |
| DamSafety Hazard | `DamSafety_Hazard` | Consolidates dam hazard data and generates ACER-11 hazard classifications (Class 1 = High / Red, 2 = Judgment / Yellow, 3 = Low / Green) from depth, velocity and arrival rasters against structures, address points and building outlines. |
| DamSafety Screening | `DamSafety_Screening` | Batch screening of North Dakota dams, and of ponds and dugouts found in a water-body layer with LiDAR: inventory prep, terrain caching, storage estimation, breach hydrographs, quick triage, 2D flood simulation, hazard classification and hand-off of chosen dams to the Runner. Output is for prioritization only. |
| DamSafety PMP (prototype) | `DamSafety_PMP` | Internal prototype port of the North Dakota statewide PMP Evaluation Tool (AWA, 2021) to QGIS Processing, plus a StreamStats basin tool and NOAA Atlas 14 tools (frequency estimates, grids, and 100- / 500- / 1000-year design storms for the inflow hydrograph and spillway check; the Atlas 14 core is shared with DamIT PMP). Not validated against ArcGIS; the PMP study data is not included. |
| DamSafety Hazard Lite | `DamSafety_HazardLite` | One Processing tool: hmax / vmax at 911-addressed structures, roads (NDDOT AADT) and railroads, and the ND REG_05.2026 Section 5.2 hazard class, from breach depth and velocity rasters. Screening aid. |
| DamSafety Finder | `DamSafety_Finder` | Finds structures that are not on the lists: fills across streams in the LiDAR (dams, dry dams, road fills), ponds and dugouts in a water-body layer, and road / rail stream crossings (culverts). Each is marked listed, unsure or new against the DWR, NID and bridge / culvert layers you give; the not-listed dams and ponds are also written for Screening tool 1. Screening aid. |

**Crest** (`dwr_crest/`) is not a QGIS plugin: it is the desk-screening app (web and desktop) that hands dams to the
Runner and Hazard. It was the `nickdbendickson/crest` repository until 2026-11-19 and came over with its full
history; see [dwr_crest/README.md](dwr_crest/README.md). Its CI is `.github/workflows/crest-*.yml`.

Install order: **Core → Setup → Data → Runner → Hazard**. DamSafety Core (`DamSafety_Core`) holds the
code the others share and must be installed first. Screening, PMP, Hazard Lite and Finder are
optional and can be added at any time. Each plugin checks the versions of the others it works with at
start-up (`DamSafety_Core/damsuite/versions.py`) and says what it needs.

## Installing

**Which route?** First time, or not a developer: **route 4** (release zips; Boann's CPU library
and LISFLOOD-FP come built). On a Mac that should get QGIS, ANUGA and everything else in one go:
route 2. For the newest code on `main`: route 1 (needs git, Python 3 and a C++ compiler).

**Routes 3 and 4 install the latest [GitHub Release](https://github.com/nickdbendickson/DWR_Plugins/releases/latest).** Each release is a dated `vYYYY.MM.DD` tag of `main`; the plugin versions in it are in that release's notes and in `DamSafety_Core/damsuite/versions.py`. `main` is usually a few days ahead of the newest release, so for the newest code build from a checkout (route 1). Release LISFLOOD-FP binaries are built from Zenodo record 13121119 with `DamSafety_Runner/scripts/patch_lisflood.py`.

**Linux checkout.** `bash tools/linux/install_dwr_suite.sh` links Core, Setup, Data, Runner, Hazard and Screening into the QGIS profile and enables them. `--check` reports QGIS, `g++` (Boann's first-run compile) and Open Sans. Restart QGIS after it runs. `export QGIS_PLUGINPATH` to the repository root is the alternative to the links. Screening is in that set because the Terrain page's Download DEM is Screening's tool when it is installed; the Runner also registers `ndbreach:downloaddem` for a USGS 3DEP DEM of one dam when Screening is absent. Start here → Download the dam list… fetches only the DWR dams and dam lines, which is enough to continue. Build an offline pack… is the rest.

**1. Build the zips from a checkout (current main, any OS with git and Python 3).**

    git clone https://github.com/nickdbendickson/DWR_Plugins.git
    cd DWR_Plugins
    python3 tools/build_release.py --out dist

`dist/` then holds one `DamSafety_<Plugin>_<version>.zip` per plugin and `SHA256SUMS`. In QGIS:
*Plugins → Manage and Install Plugins… → Install from ZIP*, one zip at a time, **DamSafety Core
first**, then the order above. These zips carry no prebuilt engine: Boann builds its CPU library
on its first run with the computer's C++ compiler (*First run*, step 3), and LISFLOOD-FP, if you
want it, is built as described under step 4 (or use the Mac installer, which builds it).

**2. Mac installer.** `tools/mac/` is a self-contained package for an Apple Silicon Mac: conda
QGIS 3.34 in its own profile, ANUGA (optional), LISFLOOD-FP (optional) built on the Mac from the official 8.3 source
with the Runner's patch, and the plugin zips (`tools/mac/README_MAC.md`).

**The install path is the suite installer, not the Plugin Manager list.** On a Mac that is
`tools/mac/install_dwr_suite_mac.sh` (route 2). On any computer, *Install from ZIP* (routes 1 and 4)
installs and enables each plugin directly. Core, Setup, Data, Runner, Screening, Hazard and Hazard
Lite are marked stable and show in the Plugin Manager browse list. PMP (an internal prototype) and
Finder are still experimental and show only when *Show also experimental plugins* is ticked.

**3. QGIS plugin repository (optional; the Plugin Manager installs the latest `v*` release, not main).**
In QGIS: *Plugins → Manage and Install Plugins… → Settings → Add…*, name it `DamSafety` and give
the URL

    https://nickdbendickson.github.io/DWR_Plugins/plugins.xml

Core, Setup, Data, Runner, Screening, Hazard and Hazard Lite are stable and show straight away.
Tick *Show also experimental plugins* to also see PMP and Finder. Then install from the *All* /
*Not installed* list in the order above.
The index is written by the release workflow (`.github/workflows/release.yml`) at every `v*` tag
and points at the zips of that GitHub Release (GitHub Pages serves it from `gh-pages` / root;
docs/CI.md, "Release").

**4. Release zips.** Download `DamSafety_<Plugin>_<version>.zip` for
each plugin from [GitHub Releases](https://github.com/nickdbendickson/DWR_Plugins/releases)
(check the file against `SHA256SUMS`), then *Install from ZIP* as in route 1. The Core zip of a
release carries Boann's CPU libraries for Windows x64, Linux x64 and macOS (Apple Silicon and
Intel), so nothing has to be compiled; the Runner zip carries the patched LISFLOOD-FP binary for
Windows, Linux x64 and Apple Silicon.

## First run

1. **Suite data folder.** *Plugins → Dam safety → Start here…* (DamSafety Setup) asks for the
   folder with the suite's layers and scans it as you type. The folder is either the offline
   pack (`ND_Dam_Suite_Pack`, read only) or a folder of your own layer files; the DWR dams layer
   is required, the others only add detail. Results never go into this folder: they go to the
   Dams folder (default `~/DamSafety/Dams`).
2. **Offline pack.** DamSafety Data's *Build offline pack…* downloads every pack layer
   (structures, roads, railroads, lifelines, hydro, DWR dams and dugouts, counties, HIFLD, ND DEQ,
   barriers, NLCD land cover) into a folder you pick and keeps it up to date; or copy a pack you
   were given. `docs/USER_GUIDE.md` has the pack formats and the pack check.
   **New to the suite?** Open *Plugins → Dam safety → Dam suite home…* and click *Try the
   sample dam…*: it sets up one real dam with its terrain and opens the breach Runner on it.
3. **Boann** (the default flood engine; nothing to install from a release). It lives in DamSafety
   Core and runs every solver on any CPU. On a Mac with Apple silicon it uses the Metal GPU by
   itself. On Windows with an Intel Arc, ACC, FV1, FV2, DG2 and sub-grid FV use the Arc by
   themselves, while NIT and the quadtree solvers run on the CPU; any other OpenCL GPU has to be
   asked for. Set `DAMSAFETY_MF_BACKEND=cpu` before starting QGIS to use the CPU for every solver,
   and `DAMSAFETY_MF_PRECISION=double` (or `single`) to choose the precision;
   the run report's *Boann ran on* row says which was used. Release zips carry the CPU libraries.
   From a checkout (route 1) the first run compiles them once with the computer's C++ compiler
   (`c++`, `clang++` or `g++`; on Windows MinGW-w64 `g++`, for example from Git for Windows or
   MSYS2), which takes a minute or two. To install one: Linux `sudo apt install g++`; macOS
   `xcode-select --install`; Windows MSYS2 (`pacman -S mingw-w64-ucrt-x86_64-gcc`, then put its
   `ucrt64\bin` on PATH). Which Boann solver and cell size to pick for which job is in
   `docs/USER_GUIDE.md`, *Your first dam* and *Which flood engine to pick*.
   **Boann is all a run needs.** Steps 4 and 5 (LISFLOOD-FP and ANUGA) are optional, as is
   HEC-RAS (the Runner writes a HEC-RAS 2D package; HEC-RAS itself is installed separately).
4. **LISFLOOD-FP** (optional: only to match an existing LISFLOOD-FP model; a build with the
   arrival-depth patch is required, an unpatched one is refused).
   - *Windows, Linux x64, macOS Apple Silicon (once a release is tagged):* the Runner zip of a GitHub Release carries a
     patched LISFLOOD-FP 8.3 under `DamSafety_Runner/bin/<platform>/`; the Runner finds it on its
     own when nothing else is set. The same binaries are attached to the release on their own.
   - *Linux (build it yourself):* `cmake`, `g++`, `python3`
     (`sudo apt install cmake g++ python3`), the LISFLOOD-FP 8.3 source from Zenodo
     (record 13121119), then `bash DamSafety_Runner/scripts/build_lisflood_linux.sh <source> <install folder>`
     or the *Build LISFLOOD-FP…* button of the Suite status dock (DamSafety Setup), whose Log shows
     the output and which remembers the executable on success.
   - *macOS:* Xcode command line tools and Homebrew (`cmake`, `libomp`), then
     `bash DamSafety_Runner/scripts/build_lisflood_macos.sh <source> <install folder>`; or the
     release asset `lisflood-macos-arm64.tar.gz` (the binary with `libomp.dylib` beside it); or the
     Mac installer, which builds it. Intel Macs build it with the same script (no release build).
   - *Windows (build it yourself):* cross-compile on Linux with MinGW-w64
     (`DamSafety_Runner/scripts/build_lisflood_windows_cross.sh`), or apply
     `scripts/patch_lisflood.py` and build with CMake and Visual Studio.
   Set another build in *Processing → Options → Providers → DamSafety Runner* or in DamSafety
   Setup's *Suite setup / status…*; *Check the model installation* (the Runner window's Tools tab, or the
   Processing Toolbox) confirms the patch is active.
5. **ANUGA** (optional, for culverts and bridges on a flexible mesh): its own conda environment
   (`DamSafety_Runner/scripts/create_anuga_env.sh`, or `micromamba create -n anuga -c conda-forge
   python=3.12 anuga=4.0.1 scipy`), then its Python interpreter in the Runner's provider settings.
6. **Run a dam.** *Plugins → Dam safety → Run a dam…* (Runner): the wizard picks the dam, the
   DEM and the scenario and opens the run tool; the results dock and the Hazard hand-off follow.
   `docs/USER_GUIDE.md`, *Your first dam*, walks through one dam from start to class.

## Documentation

- [docs/USER_GUIDE.md](docs/USER_GUIDE.md): the work-folder layout, settings, the offline pack,
  the tools and how-tos.
- [docs/CHANGELOG.md](docs/CHANGELOG.md): every change, newest first, plus the archived
  `metadata.txt` changelogs of each plugin.
- [docs/CI.md](docs/CI.md): the merge gate, the per-plugin suites, running CI locally, the
  release workflow and the QGIS plugin repository.
- [docs/gui-grammar.md](docs/gui-grammar.md): what a DamSafety window looks like and the lint
  that keeps it so.
- Each plugin folder has its own README with the tool-by-tool detail (DamSafety Core:
  [DamSafety_Core/README.md](DamSafety_Core/README.md); DamSafety Setup:
  [DamSafety_Setup/README.md](DamSafety_Setup/README.md)).

License: the plugins are GPL-3.0-or-later. The Boann flood engine in `DamSafety_Core/boann/` is
not: it is proprietary, under [DamSafety_Core/BOANN_LICENSE.txt](DamSafety_Core/BOANN_LICENSE.txt).
The engine core of the Crest app is proprietary too, under
[dwr_crest/ENGINE_CORE_LICENSE.txt](dwr_crest/ENGINE_CORE_LICENSE.txt). See [LICENSE](LICENSE).

Repository: https://github.com/nickdbendickson/DWR_Plugins (issues:
https://github.com/nickdbendickson/DWR_Plugins/issues). LISFLOOD-FP 8.3 is GPL-3.0 (University of
Bristol; the `LICENSE` file in the 8.3 source is the GNU GPL version 3, although the Zenodo
record's licence tag reads GPL-2.0); the release ships the patched source it was built from.
