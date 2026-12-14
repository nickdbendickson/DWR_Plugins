# DamSafety Setup

**Start here** for the DamSafety plugins. It finds the suite's data, then hands over to the
Runner's dam wizard. Install DamSafety Core first.

## What it adds (*Plugins → Dam safety*)

- **Start here…** One page: the suite data folder, scanned as you type. The folder is either the
  offline pack (`ND_Dam_Suite_Pack`, read only) or a folder of your own layer files. Each layer
  shows a green ✓ found or a red ✕ and what it is for. The DWR dams layer is required; the others
  (structures, roads, rail, lifelines, NID, DWR dugouts and dam lines) only add detail. Once the
  DWR dams are found, **Continue…** opens DamSafety Runner's dam wizard with the folder and the scan
  carried over. Without the Runner installed, Continue… stays off and says why.
- **Suite setup / status…** The suite settings in one window: the suite data folder, the Dams
  folder (results never go into the data folder; default `~/DamSafety/Dams`), the LISFLOOD-FP path
  (optional), and *Units shown in windows* (US customary or SI; display only).
- **Save and show status dock** (a button in *Suite setup / status…*: it saves the window's values and closes it first). What is
  installed and whether it is current: each plugin's version against the version book, the shared-code self-check (DamSafety Core's files against
  `FILES.json`), and buttons to *Build LISFLOOD-FP…* and *Create ANUGA env…* (Linux and macOS;
  the build output streams into the dock's Log).

Boann, the default flood engine, needs no setup here: it comes with DamSafety Core.

## Files

`plugin.py` (menu, Start here page, settings window), `status_dock.py` (the dock), `pack_convert.py` and `damsuite/` (shims onto DamSafety
Core). Tests: `tests/`. Changes: `metadata.txt` `changelog=` and `docs/CHANGELOG.md`.
