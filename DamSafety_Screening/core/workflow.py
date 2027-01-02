"""The logic behind the ND Dam Breach Screening popup window - pure Python, no Qt, no QGIS.

The window is a guide through the tools, not a second implementation of them. One WORK FOLDER
holds every tool's output under a fixed naming (see LAYOUT); the window reads what is there to
show which steps are done, and opens the Processing dialog of the next tool with its
parameters filled in: the output of the step before, the layers of the data package, and the
settings chosen in the window. Nothing is run by the window itself - every tool runs from its
own Processing dialog (background task, Cancel, log, history), where every filled-in value can be
changed.

The file names are a convention of this plugin, not a requirement of anything else: a step can
be run from the Processing toolbox with any other file names, and the window then simply shows
that step as not done.
"""
import csv
import json
import os
import sqlite3

from ..damsuite.layout import STEP_OUTPUTS as _STEP_OUTPUTS

PROVIDER = "nddam"

# every tool's output in the work folder (relative paths). Keys: step -> {parameter: path}
# One table for the suite: damsuite/layout.py (also used to create the standard folders).
LAYOUT = {_k: dict(_v) for _k, _v in _STEP_OUTPUTS.items()}
FIXED_OUTPUTS = frozenset({"18"})          # steps whose LAYOUT files are written under fixed names (no parameters)
RUN_SETTINGS = "settings_used.xlsx"       # 0.13: the settings a run used (the chain writes it)
REVIEW_LOG = "review_decisions.csv"       # 0.13: the Review tab's decisions
# the file (or folder) whose presence means "this step has been run"
DONE_MARK = {"0": "OUT", "1": "OUT", "2": "OUT", "3": "OUT", "4": "OUTP", "5": "OUT", "6": "OUT",
             "7": "OUT", "7b": "OUT", "8": "OUT", "9": "OUT", "11": "OUTDIR", "12": "OUT_CSV",
             "13": "OUT_CSV", "14": "REPORT", "15": "LOG", "16": "OUT", "17": "REPORT", "18": "OUT",
             "19": "OUT"}
# tool 16 writes what tools 1-4 write (for ponds): with it done, these count as done
POND_COVERS = ("1", "2", "3", "4")
REPORT_INDEX = os.path.join(LAYOUT["10"]["OUTDIR"], "index.html")
SUMMARY_CSV = os.path.join(LAYOUT["10"]["OUTDIR"], "summary.csv")

# step -> (algorithm name, title, optional?, one line)
STEPS = (
    ("0", "datapackage", "Build offline data package", True,
     "Structures, roads, railroads, flowlines, dam lines, lifelines and NID dams in one "
     "GeoPackage with standard fields; or repackage the package ND Dam Hazard exports."),
    ("16", "findponds", "Find ponds and dugouts", True,
     "Alternative to 1-4 for water bodies: the LiDAR tells embankment ponds from dugouts and holes; "
     "a dugout releases only water above the natural ground ('no breach flood' when none)."),
    ("19", "proposedam", "Propose a dam", True,
     "A crest line you draw: the embankment is inserted on a copy of the DEM (the source is not "
     "changed), the height is the crest minus the lowest ground on the line, and the storage is "
     "measured on the pre-dam bed. Takes the place of 1-4. Not part of Run all unless you tick it "
     "— the line cannot be invented."),
    ("1", "preparedams", "Prepare dam inventory", False,
     "ND DWR dams (+ NID) into one standardized dam layer."),
    ("2", "terraincache", "Cache terrain per dam", False,
     "One DEM clip per dam (USGS 3DEP or your local LiDAR tiles)."),
    ("3", "estimatestorage", "Estimate reservoir storage", False,
     "NHD waterbody + DEM: stage-storage curves and storage per dam."),
    ("4", "breachdirection", "Breach point and flow direction", False,
     "Breach point on the DWR dam line and the direction the water leaves."),
    ("18", "mergeponds", "Merge dams and ponds", True,
     "One work folder, both kinds: the DWR dams (1-4) and the ponds (16) as one set of layers for 5-10."),
    ("5", "breachhydrograph", "Breach parameters and hydrograph", False,
     "Breach width / time by the chosen equation and the outflow hydrograph."),
    ("6", "triage", "Quick screen (triage)", True,
     "About a second per dam: clears dams whose generous flood envelope reaches nothing."),
    ("7", "runbreachsim", "Run breach flood simulations", False,
     "2D flood per dam: LISFLOOD-FP or the built-in engine; parallel, resumable."),
    ("7b", "runnerhandoff", "Detailed runs with DamSafety Runner", True,
     "Send the dams that matter to DamSafety Runner."),
    ("8", "hazardclassification", "Hazard classification", False,
     "ND 5.2 / 5.3 with the ACER TM 11 charts: class, confidence, impacted features."),
    ("9", "sensitivity", "Sensitivity of the class", True,
     "Re-runs borderline dams with other breach equations and Manning n."),
    ("10", "reports", "Reports and statewide summary", False,
     "index.html, summary.csv and a page per dam."),
    ("11", "comparereference", "Compare with a reference model", True,
     "Screening rasters against HEC-RAS / DSS-WISE rasters: fit index, depth and velocity errors."),
    ("12", "estimateruntime", "Estimate the run time", True,
     "Order-of-magnitude time of step 7 for these dams, engine and settings."),
    ("13", "inventorydiff", "Inventory diff", True,
     "What changed since the last inventory: new, removed and changed dams; dam.json 'refresh'."),
    ("14", "selftest", "Self-test in this QGIS", True,
     "A synthetic valley through tools 1-8 and 10: does every tool run here?"),
    ("15", "runchain", "Run the steps in order (headless)", True,
     "The window's chain as a tool for qgis_process / scripts."),
    ("17", "preflight", "Preflight check", True,
     "A few seconds: work folder, disk, terrain service, engine, layers and fields, charts, settings - "
     "what would otherwise fail a run halfway."),
)
KEYS = tuple(s[0] for s in STEPS)
ALG = {s[0]: s[1] for s in STEPS}
TITLE = {s[0]: s[2] for s in STEPS}
OPTIONAL = frozenset(s[0] for s in STEPS if s[3])
HINT = {s[0]: s[4] for s in STEPS}


def step_order_key(key):
    """0, 1, 2, ... 7, 7b, 8, ... 19. The chain still walks KEYS (0, 16, 19, 1, ...)."""
    text = str(key)
    if text.endswith("b"):
        return (int(text[:-1]), 1)
    return (int(text), 0)


# 0.71.0 (D41): the Run tab buttons and the toolbox names use this. KEYS stays the chain's
# order; changing KEYS would change which step a run in order does next.
RUN_ORDER = tuple(sorted(KEYS, key=step_order_key))

# steps that must be done before this one makes sense; a tuple inside means "any of these"
REQUIRES = {
    "1": (), "0": (),
    "2": ("1",), "3": ("1", "2"), "4": ("1",),
    "5": ("3",), "6": ("5", "4", "2"),
    "7": (("5", "6"), "4", "2"),
    "7b": (("7", "8"), "4"),
    "8": ("7",), "9": (("3", "5"), "4", "2"), "10": ("8",),
    "11": ("7",), "12": (("5", "6"),), "13": ("1",), "14": (), "15": (), "16": (), "17": (),
    "18": ("3", "4", "16"), "19": (),
}

# settings slots that hold one of the data layers (a layer id / path chosen under Override inputs,
# else the package layer of the same meaning)
LAYER_SLOTS = (
    # key, label, package layer
    ("dwr", "ND DWR dams (tool 1)", None),
    ("nid", "NID dams (tool 1)", None),
    ("structures", "Structures", "structures"),
    ("roads", "Roads", "roads"),
    ("rail", "Railroads", "railroads"),
    ("lifelines", "Lifeline facilities", "lifelines"),
    ("streams", "3DHP flowlines (stream lines)", "flowlines"),
    ("waterbodies", "NHD waterbodies", "waterbodies"),
    ("dam_lines", "DWR dam lines", "dam_lines"),
    ("nlcd", "NLCD land cover (raster, optional)", None),
    ("culverts", "Culverts / bridges (lines; step 7b, the Runner's ANUGA)", None),
    # 0.19.4: unlisted dams the Finder plugin found - left uncut by steps 6, 7 and 9
    ("finder_dams", "Finder candidate dams (left uncut; e.g. screening_dams)", None),
)
PKG_LAYER = {k: p for k, _l, p in LAYER_SLOTS if p}
# tool 0's own inputs for the same slots
TOOL0_SLOT = {"streams": "FLOW", "waterbodies": "WB", "dam_lines": "DAML", "structures": "BLD",
              "roads": "ROADS", "rail": "RAIL", "lifelines": "LIFE", "nid": "NIDD"}
# fields of a tool-0 package layer (algorithms/data_package.PKG_FIELDS plus flags)
PKG_FIELDS = {"structures": {"occ_cls": "occ_cls", "prim_occ": "prim_occ", "mobile": "mobile",
                             "habitable": "habitable"},
              "roads": {"aadt": "aadt", "road_class": "road_class"},
              "railroads": {"passenger": "passenger", "trains_day": "trains_day"}}

# what the steps cannot work without, besides earlier steps: slot names
NEEDS_LAYER = {"3": ("waterbodies",), "4": ("dam_lines",), "8": ("structures",), "16": ("waterbodies",)}

# defaults of the settings the window keeps (saved with the QGIS project)
DEFAULT_SETTINGS = {
    "work": "", "package": "",
    "terrain_source": 0,      # tool 2: 0 USGS 3DEP, 1 local DEM folder
    # H3 (2026-10-18): tool 7 "terrain for larger clips" - 1 USGS 3DEP, not 0 cached clips only.
    # Cache only truncated floods in silence (a flood that reaches the step-2 clip edge stops
    # there and the dam is under-classified); the default now follows the terrain source the run
    # already uses (terrain_source default is 0 = 3DEP) so the clip can grow. Kept in the tool's
    # own enum range (0 cache / 1 3DEP / 2 local) so the window combo round-trips it unchanged.
    "larger_clips": 1,
    "pregrow": False,        # tool 7: 0 cached clips only, 1 3DEP, 2 local
    "local_dem": "", "engine": 4, "exe": "", "scenario": 0, "workers": 0,   # engine 4 = Boann, fast (0.69). 2 is still the built-in engine.
    "crit": 0, "chart_file": "", "runner_dem": "", "dams_folder": "", "clip": "",
    # step 7b: the Runner's models (0 = LISFLOOD-FP only, its default), force ANUGA, near-dam
    # FV1 refine and the culvert field names (empty = the Runner's synonyms)
    "runner_tier": 0, "runner_force_anuga": False, "runner_refine": False,
    "culvert_kind": "", "culvert_width": "", "culvert_height": "", "culvert_barrels": "",
    "culvert_shape": "", "culvert_name": "",
    # 0.17.46: step 7b gives the Inputs "waterbodies" layer to the Runner as its report's
    # water-body mask (WATER_MASK); off = nothing sent (the Runner's own default)
    "runner_water_mask": False,
    # 0.11: tool 7 no-breach baseline / buildings, tool 8 incremental, tools 11 / 13 inputs
    "baseline": False, "baseline_cfs": 0.0,
    "buildings": 0,           # 0 bare terrain, 1 raise the DEM, 2 Manning's n
    "building_raise_ft": 10.0, "building_n": 0.15,
    "incremental": False,
    # step 2 writes the DEM; the flood grid is its own size (0 = automatic)
    # 0.78.0: the flood grid starts at 10 m (was 20 m), Boann ACC (PierreD 2026-12-07)
    "dem_cell": 10.0, "grid_m": 10.0, "simh": 12.0, "simmax": 96.0,
    "ref_folder": "",         # tool 11: reference rasters (per-dam sub-folders / files by dam ID)
    "ref_units": 0,           # tool 11: 0 US (ft, ft/s, h), 1 metric
    "old_inventory": "",      # tool 13: the previous tool-1 layer / DWR export
    # 0.13: the suite settings file (damsuite.settings), what the Simple tab screens, the reviewer
    "settings_file": "",
    "screen_what": 0,         # 0 DWR dam inventory (1-4), 1 ponds and dugouts (16), 2 both
    "storage_choice": 0,      # 0 max, 1 normal, 2 larger of the two
    # optional steps the chain includes (CHAIN_OPTIONAL keys). 0.18.19 (usability plan, 2026-11-08):
    # the quick screen (6) is on, as in the guide and five of the six presets - the window used to
    # start with it off, so "Screen this county" gave every dam a full 2D flood. Untick "also the
    # quick screen (6)" (or store chain = "" in the settings file) to simulate every dam.
    "chain": ["6"],
    "reviewer": "",
}
# the window's choices that go to the settings file (not paths of this project / computer)
WINDOW_KEYS = ("terrain_source", "larger_clips", "engine", "scenario", "workers", "crit", "baseline",
               "baseline_cfs", "buildings", "building_raise_ft", "building_n", "incremental", "ref_units",
               "screen_what", "chain", "dem_cell", "grid_m", "simh", "simmax", "storage_choice",
               "runner_tier", "runner_refine", "culvert_kind", "culvert_width",
               "culvert_height", "culvert_barrels", "culvert_shape", "culvert_name",
               "runner_water_mask")
for _k, _l, _p in LAYER_SLOTS:
    DEFAULT_SETTINGS[_k] = ""


def shared_window_defaults():
    """Core 1.2.0: the window choices the shared defaults file sets (damsuite.shared_defaults):
    tool 7's scenario from sunny_day_start_pool (0 td = maximum pool, 1 sd = normal pool). {}
    when Core is older or the file has no usable value."""
    try:
        from ..damsuite import shared_defaults as SD
        pool = SD.value("sunny_day_start_pool")
    except Exception:                                            # noqa
        return {}
    i = {"max_pool": 0, "normal_pool": 1}.get(pool)
    return {} if i is None else {"scenario": i}


def default_settings():
    """DEFAULT_SETTINGS with the shared defaults file's window choices (read each time, so a
    change in the Shared defaults window reaches the next window opened)."""
    S = dict(DEFAULT_SETTINGS)
    S.update(shared_window_defaults())
    return S


# ------------------------------------------------------------------ paths --
def path(work, step, param):
    """Absolute path of a step's output in the work folder."""
    return os.path.join(work, LAYOUT[step][param])


def dams_folder(work, settings):
    """The folder of dam folders (tool 7b output, tool 8's dam.json status): the chosen folder,
    else <work>/Dams."""
    return (settings.get("dams_folder") or "").strip() or path(work, "7b", "DAMS_FOLDER")


def _nonempty_dir(p):
    try:
        if not os.path.isdir(p):
            return False
        with os.scandir(p) as it:
            return any(True for _ in it)
    except OSError:
        return False


def exists(work, step, param):
    p = path(work, step, param)
    return _nonempty_dir(p) if os.path.isdir(p) or not os.path.splitext(p)[1] else os.path.isfile(p)


def out(work, step, param="OUT"):
    """The output's path when it exists, else None."""
    return path(work, step, param) if work and exists(work, step, param) else None


# 0.28.0 (Crest install test 2026-11-21): a step the run-in-order chain started gets a "running" mark beside the
# chain's logs, cleared only when the step ends well. A step stopped part-way (a time limit, a cancel that kills
# qgis_process, a crash, a failed step) leaves it, and its output in the work folder is then NOT counted as done:
# a killed step 7 had already created an empty 7_simulations.gpkg, so the next run skipped step 7 and step 8 failed
# reading it.
RUNNING_DIR = "_logs"


def running_mark(work, step):
    """The file that says `step` was started by the chain and has not ended well (yet)."""
    return os.path.join(work, RUNNING_DIR, "step_{}.running".format(step))


def was_interrupted(work, step):
    """True when `step` was started by the chain and did not end well: its output is half written or stale."""
    return bool(work) and os.path.isfile(running_mark(work, step))


def mark_running(work, step):
    try:
        os.makedirs(os.path.join(work, RUNNING_DIR), exist_ok=True)
        import datetime
        with open(running_mark(work, step), "w", encoding="utf-8") as fh:
            json.dump({"step": step, "started": datetime.datetime.now().isoformat(timespec="seconds"),
                       "pid": os.getpid()}, fh)
    except OSError:
        pass


def clear_running(work, step):
    try:
        os.remove(running_mark(work, step))
    except OSError:
        pass


class ClearIncomplete(Exception):
    """The done mark is already gone, so the step is not done, but some other file stayed."""

    def __init__(self, removed, failed):
        self.removed = list(removed)
        self.failed = list(failed)
        names = ", ".join(os.path.basename(p) for p in self.failed[:4])
        super().__init__("could not delete {}: {}".format(len(self.failed), names))


def _realpath_inside(root, path):
    """The real path, or None when it is not `root` and not inside it."""
    try:
        real = os.path.realpath(path)
    except OSError:
        return None
    if real != root and not real.startswith(root + os.sep):
        return None
    return real


def _done_mark_path(work, step):
    """The file or folder `is_done` looks at. Step 10 is the report index, not the folder."""
    if str(step) == "10":
        return os.path.join(work, REPORT_INDEX)
    param = DONE_MARK.get(step)
    rel = (LAYOUT.get(step) or {}).get(param) if param else None
    return os.path.join(work, rel) if rel else None


def _rename_aside(root, path):
    """Move `path` to a hidden sibling inside `root`. Raises OSError if it cannot be moved."""
    parent = os.path.dirname(path)
    base = os.path.basename(path.rstrip(os.sep)) or "step"
    for n in range(100):
        dest = os.path.join(parent, ".{}.ndclear.{}.{}".format(base, os.getpid(), n))
        if os.path.lexists(dest):
            continue
        os.rename(path, dest)
        if _realpath_inside(root, dest) is None:
            try:
                os.rename(dest, path)
            except OSError:
                pass
            raise OSError("refusing to move {} outside the work folder".format(base))
        return dest
    raise OSError("could not move {}".format(base))


def _unlink_tree(root, real, removed, failed):
    """Delete files under a folder that is already not a done mark. `real` itself is removed."""
    for dirpath, dirnames, filenames in os.walk(real, topdown=False):
        for name in filenames:
            fp = os.path.join(dirpath, name)
            fr = _realpath_inside(root, fp)
            if fr is None or os.path.isdir(fr):
                continue
            try:
                os.remove(fr)
                removed.append(fr)
            except OSError:
                failed.append(fr)
        for name in list(dirnames):
            dp = os.path.join(dirpath, name)
            dr = _realpath_inside(root, dp)
            if not dr or dr == real or not os.path.isdir(dr):
                continue
            try:
                os.rmdir(dr)
                removed.append(dr)
            except OSError:
                pass
    try:
        os.rmdir(real)
        removed.append(real)
    except OSError:
        failed.append(real)


def _sweep_trash(root, parent, base, removed):
    """Delete a leftover from a clear that was stopped after the folder had been moved aside.

    A leftover that is still locked is left for the next clear. It is not the step's output
    anymore, so it must not fail this clear.
    """
    prefix = ".{}.ndclear.".format(base)
    junk = []
    try:
        names = os.listdir(parent)
    except OSError:
        return
    for name in names:
        if not name.startswith(prefix):
            continue
        path = os.path.join(parent, name)
        real = _realpath_inside(root, path)
        if real is None:
            continue
        if os.path.isdir(real) and not os.path.islink(path):
            _unlink_tree(root, real, removed, junk)
        else:
            try:
                os.remove(real)
                removed.append(real)
            except OSError:
                pass


def _retire_dir(root, path, removed, failed):
    """Move a step folder aside, put an empty folder back, then delete the copy.

    The empty folder is not a done mark. The slow delete is the copy, so a new run can
    use the original name while the copy is still being removed. Raises OSError when the
    folder cannot be moved; nothing in it is deleted in that case.
    """
    parent = os.path.dirname(path)
    base = os.path.basename(path.rstrip(os.sep)) or "step"
    if not os.path.lexists(path):
        _sweep_trash(root, parent, base, removed)
        return
    if os.path.islink(path) or not os.path.isdir(path):
        real = _realpath_inside(root, path)
        if real is None:
            return
        os.remove(real)
        removed.append(real)
        return
    dest = _rename_aside(root, path)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        failed.append(path)
    dest_real = _realpath_inside(root, dest)
    if dest_real is not None:
        _unlink_tree(root, dest_real, removed, failed)
    _sweep_trash(root, parent, base, removed)


def _remove_file(root, path, removed, failed):
    """Delete one file inside `root`. Raises OSError when it is still open or locked."""
    if not os.path.lexists(path):
        return
    real = _realpath_inside(root, path)
    if real is None:
        return
    if os.path.isdir(real) and not os.path.islink(path):
        _retire_dir(root, path, removed, failed)
        return
    try:
        os.remove(real)
    except OSError:
        raise
    removed.append(real)
    if real.lower().endswith(".gpkg"):
        for suffix in ("-wal", "-shm", "-journal"):
            side = real + suffix
            if not os.path.lexists(side):
                continue
            sr = _realpath_inside(root, side)
            if sr is None:
                continue
            try:
                os.remove(sr)
                removed.append(sr)
            except OSError:
                pass


def _restore_moved(pairs):
    """Put folders back after a clear that did not remove the done mark. Paths that stayed
    aside are returned; a folder that was only renamed is not a deletion."""
    stuck = []
    for original, dest in reversed(pairs):
        if not os.path.lexists(dest):
            continue
        if os.path.lexists(original):
            stuck.append(original)
            continue
        try:
            os.rename(dest, original)
        except OSError:
            stuck.append(dest)
    return stuck


def clear_step_outputs(work, step):
    """Delete one step's outputs so the next run does that step again.

    A folder that is not the done mark (step 7's rasters, beside the GeoPackage) is moved
    aside first. If the done mark cannot be removed, that folder is moved back and nothing
    is deleted: the step stays done, and a later run does not lose the rasters. The done
    mark itself is removed before any file is deleted. A folder that is the done mark
    (step 2's terrain) is moved aside and an empty folder put back; if that move fails,
    every file stays. The slow delete of the copy runs after the done mark is gone. The
    Dams folder is never deleted. A path that resolves outside `work` is left alone.

    Returns the paths removed. Raises ClearIncomplete when the done mark is gone but some
    other file could not be deleted. Raises OSError when the done mark could not be
    removed (the other outputs are then unchanged).
    """
    if step not in LAYOUT:
        raise ValueError("unknown step {!r}".format(step))
    if not work or not os.path.isdir(work):
        raise ValueError("work folder is not a directory")
    root = os.path.realpath(work)
    removed, failed = [], []
    mark = _done_mark_path(work, step)

    def same(a, b):
        return bool(a) and bool(b) and (
            os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b)))

    def holds_mark(folder):
        """True when the done mark is a file inside this folder (step 10's index)."""
        if not folder or not mark:
            return False
        return os.path.normcase(os.path.abspath(mark)).startswith(
            os.path.normcase(os.path.abspath(folder) + os.sep))

    def take(path, early):
        if not path or not os.path.lexists(path):
            if path and not os.path.splitext(os.path.basename(path))[1]:
                _sweep_trash(root, os.path.dirname(path), os.path.basename(path.rstrip(os.sep)), removed)
            return
        real = _realpath_inside(root, path)
        if real is None:
            return
        try:
            if os.path.isdir(real) and not os.path.islink(path):
                _retire_dir(root, path, removed, failed)
            else:
                _remove_file(root, path, removed, failed)
        except OSError as exc:
            if early:
                raise OSError(
                    "could not clear step {} (nothing else was deleted): {}".format(step, exc)) from exc
            failed.append(real)

    # Move sibling folders aside before the done mark is touched. A locked folder or a
    # locked done mark then leaves the step as it was, instead of a done mark with no
    # rasters or rasters with no done mark.
    parked = []
    try:
        for param, rel in LAYOUT[step].items():
            if step == "7b" and param == "DAMS_FOLDER":
                continue
            path = os.path.join(work, rel)
            if same(path, mark) or holds_mark(path):
                continue
            if not (os.path.lexists(path) and os.path.isdir(path) and not os.path.islink(path)):
                continue
            if _realpath_inside(root, path) is None:
                continue
            parked.append((path, _rename_aside(root, path)))
    except OSError as exc:
        stuck = _restore_moved(parked)
        extra = ""
        if stuck:
            extra = " (could not move back: {})".format(
                ", ".join(os.path.basename(p) for p in stuck[:4]))
        raise OSError(
            "could not clear step {} (nothing else was deleted): {}{}".format(step, exc, extra)) from exc

    try:
        if mark and os.path.lexists(mark):
            take(mark, True)
    except OSError:
        stuck = _restore_moved(parked)
        if stuck:
            raise OSError(
                "could not clear step {} and could not move {} back".format(
                    step, ", ".join(os.path.basename(p) for p in stuck[:4])))
        raise

    for path, dest in parked:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            failed.append(path)
        dest_real = _realpath_inside(root, dest)
        if dest_real is not None:
            _unlink_tree(root, dest_real, removed, failed)
        _sweep_trash(root, os.path.dirname(path),
                     os.path.basename(path.rstrip(os.sep)), removed)

    for param, rel in LAYOUT[step].items():
        if step == "7b" and param == "DAMS_FOLDER":
            continue
        path = os.path.join(work, rel)
        if same(path, mark) or any(same(path, original) for original, _dest in parked):
            continue
        # A done-mark file inside this folder (step 10) was already removed. Retire the
        # folder only then, so a lock on the index leaves the rest.
        if holds_mark(path) and os.path.lexists(mark):
            continue
        take(path, False)
    mark_file = running_mark(work, step)
    if os.path.isfile(mark_file):
        mr = _realpath_inside(root, mark_file)
        if mr:
            try:
                os.remove(mr)
                removed.append(mr)
            except OSError:
                pass
    if failed:
        raise ClearIncomplete(removed, failed)
    return removed


def remove_interrupted_output(work, step):
    """Delete the half-written output FILE of an interrupted step (its done mark, e.g. 7_simulations.gpkg) and
    return its path, or "" when there was none. Folders (terrain caches, per-dam runs) are kept: the step reuses or
    overwrites what is in them."""
    if not was_interrupted(work, step) or step not in DONE_MARK or step not in LAYOUT:
        return ""
    rel = LAYOUT[step].get(DONE_MARK[step])
    if not rel:
        return ""
    p = os.path.join(work, rel)
    if not os.path.isfile(p):
        return ""
    removed = p
    for q in (p, p + "-wal", p + "-shm", p + "-journal"):
        try:
            os.remove(q)
        except OSError:
            if q == p:
                removed = ""
    return removed


def is_done(work, step):
    if not work or not os.path.isdir(work):
        return False
    if was_interrupted(work, step):
        return False
    if step == "10":
        return os.path.isfile(os.path.join(work, REPORT_INDEX))
    if exists(work, step, DONE_MARK[step]):
        return True
    # 0.12 ponds, 0.14 a proposed dam: either one writes what tools 1-4 write
    return (step in POND_COVERS and bool(work) and os.path.isdir(work) and (
        exists(work, "16", DONE_MARK["16"]) or exists(work, "19", DONE_MARK["19"])))


def covered_by_ponds(work, step):
    """True when `step` (1-4) counts as done only because tool 16 ran in this work folder."""
    return (step in POND_COVERS and bool(work) and os.path.isdir(work)
            and not exists(work, step, DONE_MARK[step]) and exists(work, "16", DONE_MARK["16"]))


def covered_by_proposed(work, step):
    """True when `step` (1-4) counts as done only because tool 19 ran in this work folder."""
    return (step in POND_COVERS and bool(work) and os.path.isdir(work)
            and not exists(work, step, DONE_MARK[step]) and exists(work, "19", DONE_MARK["19"]))


def _mtime(work, step):
    try:
        if step == "10":
            return os.path.getmtime(os.path.join(work, REPORT_INDEX))
        return os.path.getmtime(path(work, step, DONE_MARK[step]))
    except OSError:
        return None


# ---------------------------------------------------------------- package --
def _phrase(label):
    """A slot label in running text: no '(tool 1)' note, first letter lower case unless it
    starts an acronym ('3DHP flowlines', 'Roads' -> 'roads')."""
    label = label.split(" (")[0]
    return label[0].lower() + label[1:] if len(label) > 1 and label[1].islower() else label


def package_layers(pkg):
    """Table names of a GeoPackage, {} when it cannot be read."""
    try:
        from . import package as pk
        return pk.gpkg_layers(pkg)
    except Exception:                                            # noqa
        return {}


def package_path(work):
    """The tool-0 output when it exists."""
    return out(work, "0")


def slot_source(slot, work, settings):
    """The layer to give a tool for a data slot.

    An Inputs choice wins. Otherwise the individual GeoPackage in the suite folder
    wins over a combined tool-0 package, so processing reads those files. A package
    layer is '<file>|layername=<name>'. With settings['package_work'] (a one-dam
    run), the package is looked for in that folder."""
    v = (settings.get(slot) or "").strip()
    if v:
        return v
    try:
        from ..damsuite.suite_fill import layers_for_settings
        found = layers_for_settings(settings)
        if found.get(slot):
            return found[slot]
    except Exception:                                            # noqa
        pass
    name = PKG_LAYER.get(slot)
    pkg_work = (settings.get("package_work") or "").strip() or work
    pkg = package_path(pkg_work) if pkg_work else None
    if name and pkg and name in package_layers(pkg):
        return "{}|layername={}".format(pkg, name)
    return None


def _from_package(slot, work, settings):
    """True when the slot's value is a layer of the tool-0 package (so its standard
    field names are known). An individual GeoPackage is not that package."""
    if (settings.get(slot) or "").strip():
        return False
    src = slot_source(slot, work, settings) or ""
    pkg_work = (settings.get("package_work") or "").strip() or work
    pkg = package_path(pkg_work) if pkg_work else ""
    return bool(pkg) and src.startswith(pkg)


# --------------------------------------------------------------- statuses --
def _older_than_inputs(work, key):
    """Why a done step is older than what it was made from; '' when it is not."""
    changed = changed_inputs(work, key)
    if changed is not None:                                      # 0.11: by content (manifest)
        return "input(s) changed since this step ran: {}".format(", ".join(changed)) if changed else ""
    mt = _mtime(work, key)                                       # no manifest: by dates
    newer = [r for r in _flat_requirements(key) if is_done(work, r)
             and mt is not None and (_mtime(work, r) or 0) > mt + 1]
    return "step {} was run again after this one".format(", ".join(newer)) if newer else ""


def _wants_quick_screen(settings, include=None):
    """Is the quick screen (6) part of the run? `include`: the run's optional steps; None = the window's choice."""
    return "6" in (((settings or {}).get("chain", DEFAULT_SETTINGS["chain"]) or ()) if include is None else include)


def quick_screen(work, settings, include=None):
    """0.84.0: step 6's layer when steps 7 and 12 may leave out the dams it cleared: step 6 is part of the run, and
    its layer is not older than what it was made from. None otherwise: every dam is simulated."""
    if not _wants_quick_screen(settings, include) or not out(work, "6"):
        return None
    # 0.52.0: nor one made before the rating guard and the corridor
    return None if results_moved(work, "6") or _older_than_inputs(work, "6") else out(work, "6")


def _quick_screen_outdated(work, settings, include=None):
    """Why step 7's floods rest on a quick screen this run would not use; '' when they do not."""
    left_out = (sim_status_counts(work) or {}).get("triage")
    if left_out and not _wants_quick_screen(settings, include):
        return "the quick screen (6) left out {} dam(s) and is not part of this run".format(len(left_out))
    used = (((manifest_of(work, "7") or {}).get("inputs") or {}).get("DAMS") or {}).get("path") or ""
    if os.path.basename(used) == LAYOUT["6"]["OUT"] and not quick_screen(work, settings, ("6",)):
        return "it read the quick screen (6), which is out of date"
    return ""


def statuses(work, settings, include=None):
    """[(step, title, state, note)] for the window. state: 'done', 'stale' (an earlier step was
    run again after this one), 'ready', 'waiting', 'optional'. note: what is missing or why.
    `include`: the optional steps of a run in order (None: the ones ticked in the window)."""
    rows = []
    for key in KEYS:
        done = is_done(work, key)
        missing = _missing_requirements(work, key)
        notes = []
        for slot in NEEDS_LAYER.get(key, ()):
            if slot_source(slot, work, settings) is None:
                label = dict((k, l) for k, l, _p in LAYER_SLOTS)[slot]
                notes.append("no {} layer (Override inputs on the Run tab, or build the data package)".format(_phrase(label)))
        if done and covered_by_proposed(work, key):
            rows.append((key, TITLE[key], "done", "made by step 19 (proposed dam)"))
            continue
        if done and covered_by_ponds(work, key):
            rows.append((key, TITLE[key], "done", "made by step 16 (ponds and dugouts)"))
            continue
        if done:
            older = _older_than_inputs(work, key)
            moved = results_moved(work, key) or (
                (_quick_screen_outdated(work, settings, include) or _floods_unproven(work)) if key == "7" else "")
            failed = failed_floods(work, retry_only=True) if key == "7" else []
            if failed:
                state = "stale"
                notes.insert(0, "the flood failed on the terrain download, or was stopped, for {} dam(s) ({}{}): "
                                "run it again".format(len(failed), ", ".join(failed[:6]),
                                                      " ..." if len(failed) > 6 else ""))
            elif moved:
                state = "stale"
                notes.insert(0, moved)
            elif older:
                state = "stale"
                notes.insert(0, older)
            else:
                state = "done"
        elif missing:
            state = "waiting"
            notes.insert(0, "needs step {}".format(" and ".join(missing)))
        else:
            state = "optional" if key in OPTIONAL else "ready"
        rows.append((key, TITLE[key], state, "; ".join(notes)))
    return rows


def manifest_of(work, step):
    """The manifest dict of a step's marker output (core/manifest.py), or None."""
    from . import manifest as mf
    if step == "10":
        p = os.path.join(work, LAYOUT["10"]["OUTDIR"])
    else:
        p = path(work, step, DONE_MARK[step])
    mp = mf.manifest_path_for(p) if os.path.exists(p) else None
    return mf.read(mp) if mp and os.path.isfile(mp) else None


def changed_inputs(work, step):
    """Labels of the step's recorded input files whose content changed (by SHA-256) since it
    ran; [] when none did; None when the step has no manifest (run before 0.11, or the tool
    wrote nothing on disk)."""
    m = manifest_of(work, step)
    if m is None:
        return None
    from . import manifest as mf
    try:
        return mf.changed_inputs(m)
    except Exception:                                            # noqa
        return None


# 0.52.0: step -> (the release that moved its results, a field that release added, what changed). Only
# input digests were compared, so a triage made by 0.47 (DWR-2636 and DWR-10551, both DWR High, cleared on
# the envelope alone) stayed 'done' after the upgrade and tool 7 skipped those dams.
# 0.58.0: roads without AADT take the matched traffic count (a US / State highway with more than 2,000 a day
# was Medium, not High): steps 6 and 8 made before it show out of date. Step 6's rule moves to 0.58.0 (it covers
# the 0.52.0 one): its corridor now counts a local road matched to over 2,000 as High-capable, so an older clear
# could be wrong and tool 7 must not keep skipping it.
# 0.84.0: step 8's check of downstream dams knew only the dams of step 7's layer (one, in a one-dam run).
RESULTS_MOVED = {"6": ("0.58.0", "tri_aadt", "the rating guard and the downstream corridor check (0.52.0) and "
                                             "the traffic counts for roads without AADT"),
                 "8": ("0.84.0", "hz_dams", "the check of downstream dams against the whole inventory (ND 5.3) and "
                                            "the traffic counts for roads without AADT (0.58.0)")}


def _version_tuple(text):
    try:
        return tuple(int(x) for x in str(text).strip().split("."))
    except ValueError:
        return None


def _gpkg_columns(p):
    """Lower-case column names of a GeoPackage's feature tables (sqlite, read only); None when unreadable."""
    try:
        con = sqlite3.connect("file:{}?mode=ro".format(p), uri=True)
        try:
            cols = set()
            for (t,) in con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchall():
                cols |= {str(r[1]).lower() for r in con.execute('PRAGMA table_info("{}")'.format(t))}
            return cols
        finally:
            con.close()
    except Exception:                                            # noqa
        return None


def results_moved(work, step):
    """Why `step`'s output is out of date although its inputs are not: it was made before the release that
    moved its results (RESULTS_MOVED) - by the manifest's tool version, else (no manifest) by the field that
    release added. '' when it is not, or when that cannot be told."""
    rule = RESULTS_MOVED.get(step)
    if not rule:
        return ""
    since, field, what = rule
    made = _version_tuple(str((manifest_of(work, step) or {}).get("tool") or "").rsplit(" ", 1)[-1])
    if made is not None:
        old, by = made < _version_tuple(since), "Screening " + ".".join(map(str, made))
    else:
        cols = _gpkg_columns(path(work, step, DONE_MARK[step]))
        old, by = bool(cols) and field not in cols, "a Screening release"
    return "made by {}, before {} of {}: run it again".format(by, what, since) if old else ""


def _floods_unproven(work):
    """Why step 7's layer is out of date although its inputs are not: before 0.84.0 a stored flood was read back
    whatever it was made from, so a dam it gives as 'cached' may have the flood of an earlier breach. '' when it was
    made since, or ran every dam itself."""
    n = len((sim_status_counts(work) or {}).get("cached") or ())
    if not n:
        return ""
    made = _version_tuple(str((manifest_of(work, "7") or {}).get("tool") or "").rsplit(" ", 1)[-1])
    if made is not None:
        old = made < (0, 84, 0)
    else:                                                    # no manifest: every flood stored since has "inputs"
        sims, proven = path(work, "7", "OUTDIR"), []
        for name in (os.listdir(sims) if os.path.isdir(sims) else ()):
            if name.endswith("_sim.json"):
                try:
                    with open(os.path.join(sims, name), encoding="utf-8") as fh:
                        proven.append("inputs" in json.load(fh))
                except (OSError, ValueError):
                    proven.append(False)
        old = not proven or not all(proven)
    return ("{} dam(s) have a flood stored by an earlier run, reused before Screening 0.84.0 without a check that it "
            "belongs to the present breach, terrain and settings: run it again".format(n)) if old else ""


def _flat_requirements(key):
    flat = []
    for r in REQUIRES.get(key, ()):
        flat.extend(r if isinstance(r, tuple) else (r,))
    return flat


def _done_for_chain(work, key, both=False):
    """is_done, except that with 'both' (step 18 wanted) steps 1-4 do not count as done just
    because tool 16 ran: the DWR dams must be prepared too."""
    if both and key in POND_COVERS and (covered_by_ponds(work, key) or covered_by_proposed(work, key)):
        return False
    return is_done(work, key)


def _missing_requirements(work, key, both=False):
    missing = []
    for r in REQUIRES.get(key, ()):
        alts = r if isinstance(r, tuple) else (r,)
        if not any(_done_for_chain(work, a, both) for a in alts):
            missing.append(" or ".join(alts))
    return missing


def next_step(work, settings=None):
    """The first step, in order, that is not done and can be started; optional steps are
    skipped. None when everything required is done."""
    for key in KEYS:
        if key in OPTIONAL or is_done(work, key):
            continue
        if not _missing_requirements(work, key):
            return key
        return None
    return None


def _one_proposed_dem(work):
    """The conditioned clip when step 19 wrote exactly one dam (not the natural copy)."""
    d = out(work, "19", "TERRAIN") if work else None
    if not d:
        return None
    try:
        names = [n for n in os.listdir(d) if n.startswith("dam_") and n.lower().endswith(".tif")
                 and "_natural" not in n.lower()]
    except OSError:
        return None
    return os.path.join(d, names[0]) if len(names) == 1 else None


# --------------------------------------------------------------- defaults --
def _layer_fields(uri):
    """Field names of a GeoPackage layer ('path|layername=x'; no layer name: dwr_dams), read with sqlite;
    [] when it cannot be read (a shapefile, a missing file)."""
    if not uri:
        return []
    path, layer = uri, None
    if "|layername=" in uri:
        path, layer = uri.split("|layername=", 1)
    try:
        con = sqlite3.connect("file:{}?mode=ro".format(path), uri=True)
        rows = con.execute('PRAGMA table_info("{}")'.format(layer or "dwr_dams")).fetchall()
        con.close()
        return [r[1] for r in rows]
    except Exception:
        return []


def _saved_field_map(work, S):
    """Tool 1's field choices: the window's field map, updated from the work folder's 1_fields.json."""
    saved = dict(S.get("field_map") or {})
    fmap = os.path.join(work, "1_fields.json") if work else ""
    if fmap and os.path.isfile(fmap):
        try:
            with open(fmap, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                saved.update(loaded)
        except (OSError, ValueError):
            pass
    return saved


def defaults(step, work, settings, include=None):
    """The parameters to fill in for tool `step` (only values that are known; a parameter
    left out keeps its own default). `include`: the optional steps of a run in order (None: the
    ones ticked in the window)."""
    S = default_settings()
    S.update(settings or {})
    p = {}

    def put(key, value):
        if value not in (None, ""):
            p[key] = value

    def src(slot):
        return slot_source(slot, work, S)

    def more(slot):
        """Extra individual GeoPackages for a slot, ';;' separated, or ''."""
        try:
            from ..damsuite.suite_fill import layers_for_settings, more_uris
            return more_uris(layers_for_settings(S), slot)
        except Exception:                                        # noqa
            return ""

    def o(st, param="OUT"):
        return out(work, st, param)

    def triage():
        # tool 7 skips the dams it cleared; when it may not be used, tool 5's dams (every dam simulated)
        return quick_screen(work, S, include)

    def dugouts():
        """0.17.54: the DWR dugouts (points and polygons) of the suite folder for tools 1 and 16,
        found by suite_fill (no Inputs row of their own); nothing found = no change."""
        put("DUGOUTS", src("dugouts"))
        put("DUGOUT_POLYS", src("dugout_polygons"))

    def folder(st, param):
        return path(work, st, param)

    # 0.12: the outputs of tool 16 stand in for those of tools 2, 3 and 4 (ponds and dugouts)
    # 0.13: the merged layers (18) win when both kinds were screened in one folder
    def dams3():
        return o("18") or o("3") or o("19") or o("16")

    def curves():
        return o("18", "CURVES") or o("3", "CURVES") or o("19", "CURVES") or o("16", "CURVES")

    def bpts():
        return o("18", "OUTP") or o("4", "OUTP") or o("19", "OUTP") or o("16", "OUTP")

    def demdir():
        return o("18", "TERRAIN") or o("2") or o("19", "TERRAIN") or o("16", "TERRAIN")

    def damlines():
        # a proposed dam has no DWR line: the crest line written by step 19 stands in
        return src("dam_lines") or o("19", "CREST")

    def fields(slot, names):
        """standard field names of the package layer, when the layer comes from the package"""
        if _from_package(slot, work, S):
            table = PKG_LAYER[slot]
            for key, fld in names.items():
                put(key, PKG_FIELDS[table].get(fld))

    def all_dams(key):
        """The DWR dams and their class / id fields as step 1 reads them (a field map, else the aliases)."""
        dwr_uri = src("dwr")
        put(key, dwr_uri)
        if dwr_uri:
            from .inventory import DWR_ALIASES, match_fields
            saved, found = _saved_field_map(work, S), match_fields(_layer_fields(dwr_uri), DWR_ALIASES)
            put(key + "_CLS", saved.get("DWR_HZ") or found.get("HZ"))
            put(key + "_ID", saved.get("DWR_ID") or found.get("ID"))

    for param, rel in LAYOUT[step].items():               # the outputs
        if param != "DAMS_FOLDER" and step not in FIXED_OUTPUTS:
            put(param, os.path.join(work, rel))

    if step == "0":
        pkg = (S.get("package") or "").strip()
        if pkg and os.path.isfile(pkg):
            put("PACKAGE", pkg)
        put("CLIP", S.get("clip"))
        for slot, param in TOOL0_SLOT.items():
            put(param, src(slot))
    elif step == "1":
        # 0.18.1: the dam layers resolve as the preflight resolves them (an Inputs choice, else
        # the suite folder / package): with only suite_folder in the settings the preflight
        # passed and step 1 stopped with 'Provide a DWR layer, an NID layer, or both'
        dwr_uri, nid_uri = src("dwr"), src("nid")
        put("DWR", dwr_uri)
        put("NID", nid_uri)
        put("ONLY_IDS", S.get("only_ids"))
        dugouts()
        from .inventory import DWR_ALIASES, NID_ALIASES, match_fields, is_max_pool_area
        saved = _saved_field_map(work, S)
        for prefix, uri, aliases in (("DWR", dwr_uri, DWR_ALIASES),
                                     ("NID", nid_uri, NID_ALIASES)):
            matched = match_fields(_layer_fields(uri), aliases)
            for role, field in matched.items():
                key = "{}_{}".format(prefix, role)
                keep = saved.get(key)
                if role == "SA" and is_max_pool_area(keep):
                    # 0.17.49: a field map saved before the fix put max_pool_area in the
                    # normal-pool area box; the normal-pool field is used instead
                    keep = None
                put(key, keep or field)
        put("COUNTY", S.get("inventory_county"))
    elif step == "2":
        put("DAMS", o("1"))
        put("SRC", S["terrain_source"])
        put("LOCAL", S.get("local_dem"))
        put("CELL", float(S.get("dem_cell") if S.get("dem_cell") is not None else 10.0))
    elif step == "3":
        put("DAMS", o("1"))
        put("WB", src("waterbodies"))
        put("DEMDIR", o("2"))
        put("STORAGE_CHOICE", int(S.get("storage_choice") or 0))     # tool 3 only (0.17.27)
        put("LINES", src("dam_lines"))        # 0.17.56: the crest at mid-crest of the dam line
    elif step == "4":
        put("DAMS", o("3") or o("1"))
        put("LINES", src("dam_lines"))
        put("WB", src("waterbodies"))
        put("DEMDIR", o("2"))
    elif step == "5":
        put("DAMS", dams3())
        put("CURVES", curves())
        put("BPTS", bpts())
    elif step == "6":
        put("DAMS", o("5"))
        put("BPTS", bpts())
        put("DEMDIR", demdir())
        put("BLD", src("structures"))
        fields("structures", {"OCC": "occ_cls", "PRIM": "prim_occ"})
        put("ROADS", src("roads"))
        put("RAIL", src("rail"))
        put("LIFELINES", src("lifelines"))
        put("ROADS_MORE", more("roads"))
        put("AADT_LAYERS", more("aadt"))      # 0.58.0: HPMS, NDDOT counts, county roads (as step 8)
        put("LIFE_MORE", more("lifelines"))
        put("BLD_MORE", more("structures"))
        put("STREAMS", src("streams"))
        put("DAMLINES", damlines())
        put("PROTECT", src("finder_dams"))
        put("ONLY_IDS", S.get("only_ids"))
        # 0.52.0 downstream corridor: waterbody shores, the DWR dams for the cascade rule, and the
        # local DEM (when there is one) to prove a closed basin where the streams end
        put("WATERBODIES", src("waterbodies"))
        all_dams("CORR_DAMS")
        put("CORR_TERRAIN", 2 if S.get("local_dem") else 0)
        put("CORR_LOCAL", S.get("local_dem"))
        fields("rail", {"RAIL_PAX": "passenger", "RAIL_TRAINS": "trains_day"})   # as step 8
    elif step == "7":
        put("DAMS", triage() or o("5"))
        put("BPTS", bpts())
        put("DEMDIR", demdir())
        put("TSRC", S["larger_clips"])
        put("LOCAL", S.get("local_dem"))
        put("ENGINE", S["engine"])
        put("EXE", S.get("exe"))
        put("SCEN", S["scenario"])
        put("CURVES", curves())
        put("CELL", float(S["grid_m"] if S.get("grid_m") is not None else 10.0))
        put("SIMH", float(S.get("simh") if S.get("simh") is not None else 4.0))
        put("SIMMAX", float(S.get("simmax") if S.get("simmax") is not None else 12.0))
        # 0.68.0 (installer test 2026-11-30, Absaraka on a Mac): the chain never passed the terrain-clip reach limit,
        # so step 7 was stuck at run_breach_sim's 8 mi default and the flood was cut off there. Pass it when set.
        _rmax = reach_limit_ft(S)
        if _rmax is not None:
            put("RMAX_FT", _rmax)
        put("STREAMS", src("streams"))
        put("DAMLINES", damlines())
        put("PROTECT", src("finder_dams"))
        put("NLCD", src("nlcd"))
        if int(S.get("workers") or 0) > 0:
            put("WORKERS", int(S["workers"]))
        # 0.11: no-breach baseline and buildings as obstructions
        if S.get("baseline"):
            p["BASELINE"] = True
            put("BASELINE_CFS", float(S.get("baseline_cfs") or 0.0))
        bmode = int(S.get("buildings") or 0)
        if bmode:
            p["BUILDINGS"] = bmode
            put("BLD", src("structures"))
            put("BUILDING_RAISE_FT", float(S.get("building_raise_ft") or 10.0))
            put("BUILDING_N", float(S.get("building_n") or 0.15))
    elif step == "7b":
        put("DAMS", o("8") or o("7"))
        put("BPTS", bpts())
        put("DEM", (S.get("runner_dem") or "").strip() or _one_proposed_dem(work))
        p["DAMS_FOLDER"] = dams_folder(work, S)
        put("CURVES", curves())
        pts = src("structures")
        pkg = package_path(work)
        # the package's structure_points whenever the engineer named no structures layer: the
        # package's own "structures" (polygons) used to win, so the Runner got polygons
        if not (S.get("structures") or "").strip() and pkg and "structure_points" in package_layers(pkg):
            pts = "{}|layername=structure_points".format(pkg)     # the Runner's receptors are points
        put("BLD", pts)
        if _from_package("structures", work, S):
            put("S_OCC", "occ_cls")
            put("S_MOBILE", "mobile")
            put("S_HABITABLE", "habitable")
        put("ROADS", src("roads"))
        fields("roads", {"R_AADT": "aadt", "R_CLASS": "road_class"})
        put("RAIL", src("rail"))
        fields("rail", {"T_TRAINS": "trains_day", "T_PASSENGER": "passenger"})
        put("LIFELINES", src("lifelines"))
        put("ROADS_MORE", more("roads"))
        put("BLD_MORE", more("structures"))
        put("LIFE_MORE", more("lifelines"))
        put("CHART_FILE", S.get("chart_file"))
        # 0.17.22: one engine choice; an old runner_force_anuga = True means engine 1.
        # This is the Runner TIER (0 LISFLOOD-FP only, 1 then ANUGA, 2 then HEC-RAS), not the
        # flood solver. Boann is the Runner FLOOD_ENGINE default (index 1). 7b does not send
        # FLOOD_ENGINE, so a fresh hand-off uses that default. Index 1 here would mean ANUGA.
        from .handoff import effective_engine
        eng = effective_engine(S.get("runner_tier"), S.get("runner_force_anuga"))
        if eng:
            p["ENGINE"] = eng
        if S.get("runner_refine"):
            p["REFINE_NEAR"] = True
        if S.get("runner_water_mask") and src("waterbodies"):       # 0.17.46
            p["WATER_MASK_MODE"] = 2                                  # handoff.WATER_MASK_LAYER
            p["WATER_MASK"] = src("waterbodies")
        put("CULVERTS", src("culverts"))
        if src("culverts"):
            for key, name in (("C_KIND", "culvert_kind"), ("C_WIDTH", "culvert_width"),
                              ("C_HEIGHT", "culvert_height"), ("C_BARRELS", "culvert_barrels"),
                              ("C_SHAPE", "culvert_shape"), ("C_NAME", "culvert_name")):
                put(key, (S.get(name) or "").strip())
    elif step == "8":
        put("SIM", o("7"))
        all_dams("ALL_DAMS")                    # 0.84.0: the 5.3 check of downstream dams, in a one-dam run too
        put("ALL_DAMS_NID", src("nid"))
        put("BLD", src("structures"))
        fields("structures", {"OCC": "occ_cls", "PRIM": "prim_occ"})
        put("ROADS", src("roads"))
        put("RAIL", src("rail"))
        fields("rail", {"RAIL_PAX": "passenger", "RAIL_TRAINS": "trains_day"})
        put("LIFELINES", src("lifelines"))
        put("ROADS_MORE", more("roads"))
        # 0.58.0: the traffic counts roads without AADT take (none found: the files next to the roads layer)
        put("AADT_LAYERS", more("aadt"))
        put("LIFE_MORE", more("lifelines"))
        put("BLD_MORE", more("structures"))
        df = dams_folder(work, S)
        if os.path.isdir(df):                               # tool 8 creates no folder
            put("DAMS_FOLDER", df)
        put("CRIT", S["crit"])
        put("CHART_FILE", S.get("chart_file"))
        if S.get("incremental"):
            p["INCREMENTAL"] = True
    elif step == "9":
        put("DAMS", dams3() or o("5"))
        put("CURVES", curves())
        put("BPTS", bpts())
        put("DEMDIR", demdir())
        put("ENGINE", S["engine"])
        put("EXE", S.get("exe"))
        if int(S.get("workers") or 0) > 0:
            put("WORKERS", int(S["workers"]))
        put("STREAMS", src("streams"))
        put("DAMLINES", damlines())
        put("PROTECT", src("finder_dams"))
        put("NLCD", src("nlcd"))
        all_dams("ALL_DAMS")                  # 0.84.0: as step 8
        put("ALL_DAMS_NID", src("nid"))
        put("BLD", src("structures"))
        put("ROADS", src("roads"))
        put("RAIL", src("rail"))
        put("LIFELINES", src("lifelines"))
        put("ROADS_MORE", more("roads"))
        put("AADT_LAYERS", more("aadt"))      # 0.58.0: as step 8
        put("LIFE_MORE", more("lifelines"))
        put("BLD_MORE", more("structures"))
        put("CRIT", S["crit"])
        put("CHART_FILE", S.get("chart_file"))
    elif step == "10":
        put("HAZ", o("8"))
        put("IMP", o("8", "IMP"))
        put("SENS", o("9"))
        put("BPTS", bpts())
        put("DEMDIR", demdir())
    elif step == "11":
        put("SIM", o("7"))
        put("SIMDIR", o("7", "OUTDIR"))
        put("SCEN", S["scenario"])
        put("REF_FOLDER", (S.get("ref_folder") or "").strip())
        put("REF_UNITS", int(S.get("ref_units") or 0))
    elif step == "12":
        put("DAMS", triage() or o("5"))
        put("SCEN", S["scenario"])
        put("ENGINE", S["engine"])
        put("DEMDIR", demdir())
        put("CELL", float(S["grid_m"] if S.get("grid_m") is not None else 10.0))
        put("SIMH", float(S.get("simh") if S.get("simh") is not None else 4.0))
        put("SIMMAX", float(S.get("simmax") if S.get("simmax") is not None else 12.0))
        if int(S.get("workers") or 0) > 0:
            put("WORKERS", int(S["workers"]))
    elif step == "13":
        put("NEW", o("1"))
        put("OLD", (S.get("old_inventory") or "").strip())
        df = dams_folder(work, S)
        if os.path.isdir(df):
            put("DAMS_FOLDER", df)
    elif step == "14":
        # Self-test in this QGIS, not a flood of a real dam (STEPS "14"). Its own tool
        # default is the built-in engine. A real run's default is Boann (engine 4).
        put("ENGINE", 2)
    elif step == "16":
        put("COUNTY", S.get("inventory_county"))  # step 16 county
        put("WB", src("waterbodies"))
        put("SRC", S["terrain_source"])
        put("LOCAL", S.get("local_dem"))
        put("ONLY_IDS", S.get("only_ids"))
        dugouts()
    elif step == "19":
        put("SRC", S["terrain_source"])
        put("LOCAL", S.get("local_dem"))
        put("ONLY_IDS", S.get("only_ids"))
        p["DAMS_FOLDER"] = dams_folder(work, S)
    elif step == "18":
        put("WORK", work)
    elif step == "15":
        put("WORK", work)
        sf = (S.get("settings_file") or "").strip()
        put("SETTINGS", sf if sf and os.path.isfile(sf) else json.dumps({k: v for k, v in S.items() if k != "work"}))
    elif step == "17":
        put("WORK", work)
        sf = (S.get("settings_file") or "").strip()
        put("SETTINGS", sf if sf and os.path.isfile(sf) else json.dumps({k: v for k, v in S.items() if k != "work"}))
        inc = [i for i, k in enumerate(CHAIN_OPTIONAL) if k in (S.get("chain") or [])]
        if inc:
            put("INCLUDE", inc)
    return p


# ------------------------------------------------------------ one dam --
ONE_DAM_DIR = "one_dam"


def safe_name(text):
    """A folder name from a dam ID ('DWR-5289' stays; odd characters become '_')."""
    out = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(text or "").strip())
    return out.strip("._") or "dam"


def one_dam_work(work, dam_id):
    """<work>/one_dam/<dam id>: the work folder of a single-dam run (0.13 'Run one dam')."""
    return os.path.join(work, ONE_DAM_DIR, safe_name(dam_id))


def one_dam_settings(settings, work, dam_id):
    """The window's settings for a single-dam run: the dam filter for tools 1 / 16, and the
    package of the main work folder."""
    S = dict(settings or {})
    S["only_ids"] = str(dam_id).strip()
    S["package_work"] = work
    return S


def one_dam_runs(work):
    """[(dam id, folder)] of the single-dam runs under a work folder."""
    root = os.path.join(work, ONE_DAM_DIR) if work else ""
    if not root or not os.path.isdir(root):
        return []
    return [(n, os.path.join(root, n)) for n in sorted(os.listdir(root)) if os.path.isdir(os.path.join(root, n))]


def dam_choices(work, settings, read_rows):
    """[(id, label)] of the dams the engineer can pick for a one-dam run. `read_rows(ref,
    fields)` returns [(v1, v2, ...)] of a layer (the window reads QGIS layers, the tests files).
    From 1_dams.gpkg when it exists, else the DWR layer (structure_ / dam_name), else the pond
    layer; [] when nothing can be read."""
    S = default_settings()
    S.update(settings or {})
    found = []
    dams = out(work, "1") if work else None
    try:
        if dams:
            for did, name in read_rows(dams, ("dam_id", "name")) or []:
                if did not in (None, ""):
                    found.append((str(did), "{} {}".format(did, name or "").strip()))
        if not found and slot_source("dwr", work, S):
            # 0.76.0: the suite GeoPackage names the id field structure_id, the DWR shapefile export
            # structure_ (10 characters); read every spelling, case does not matter (see _read_rows).
            from .inventory import DWR_ALIASES
            id_names = tuple(DWR_ALIASES["ID"][:2]) + ("structure_i",)
            name_names = tuple(DWR_ALIASES["NAME"])
            county = (S.get("inventory_county") or "").strip().lower()
            rows = read_rows(slot_source("dwr", work, S), id_names + name_names + ("county",)) or []
            for row in rows:
                sid = next((v for v in row[:len(id_names)] if v not in (None, "")), None)
                if sid in (None, ""):
                    continue
                name = next((v for v in row[len(id_names):len(id_names) + len(name_names)]
                             if v not in (None, "")), "")
                if county and str(row[-1] or "").strip().lower() not in ("", county):
                    continue                      # another county (a dam with no county stays listed)
                found.append(("DWR-{}".format(sid), "DWR-{} {}".format(sid, name or "").strip()))
        ponds = out(work, "16") if work else None
        if ponds:
            for did, name in read_rows(ponds, ("dam_id", "name")) or []:
                if did not in (None, ""):
                    found.append((str(did), "{} {}".format(did, name or "").strip()))
    except Exception:                                            # noqa - a layer that cannot be read
        pass
    seen, uniq = set(), []
    for did, label in found:
        if did not in seen:
            seen.add(did)
            uniq.append((did, label))
    return uniq


# ------------------------------------------------------- the settings file --
PLUGIN_KEY = "ndscreen"


def reach_limit_ft(settings):
    """Tool 7's largest terrain clip half-width (RMAX_FT) from the settings, or None for the tool's own default
    (42,240 ft = 8 mi). 0.68.0: keys 'rmax_ft' (feet, wins) or 'rmax_mi' (miles), given in a settings JSON (the
    desk writes one); a value that is not a positive, finite number counts as not set, and a value under the
    tool's 1,500 ft minimum is raised to it."""
    S = settings or {}
    for key, per in (("rmax_ft", 1.0), ("rmax_mi", 5280.0)):
        v = S.get(key)
        if v is None or v == "" or isinstance(v, bool):
            continue
        try:
            ft = float(v) * per
        except (TypeError, ValueError):
            continue
        if ft != ft or ft in (float("inf"), float("-inf")) or ft <= 0:
            continue
        return max(ft, 1500.0)
    return None


def window_settings_from(sf):
    """The window's choices stored in a suite settings file (its 'window' rows) as the keys of
    DEFAULT_SETTINGS, typed like the defaults. Unknown keys are ignored."""
    out = {}
    try:
        rows = sf.window(PLUGIN_KEY)
    except Exception:                                            # noqa
        return out
    for k, v in rows.items():
        if k not in DEFAULT_SETTINGS or k in ("work", "package"):
            continue
        d = DEFAULT_SETTINGS[k]
        try:
            if k == "chain":
                out[k] = [x.strip() for x in str(v).split(",") if x.strip()] if not isinstance(v, list) else v
            elif isinstance(d, bool):
                out[k] = str(v).strip().lower() in ("true", "yes", "1", "y") if not isinstance(v, bool) else v
            elif isinstance(d, int):
                out[k] = int(float(v))
            elif isinstance(d, float):
                out[k] = float(v)
            else:
                out[k] = str(v)
        except (TypeError, ValueError):
            continue
    # 0.17.22: the old 'force ANUGA' box is the engine choice now (not stored on its own any
    # more, so it cannot keep forcing ANUGA unseen): True -> runner_tier 1
    if out.pop("runner_force_anuga", False):
        out["runner_tier"] = 1
    return out


def window_settings_to(sf, settings, defaults=True):
    """Put the window's shareable choices into a suite settings file object. `defaults=False`
    (the window's autosave into a file that exists): a choice still at its default and not yet
    stored is left out, so only what the engineer changed goes into the shared file; a stored
    choice is updated as usual. A run's record (write_run_settings) keeps every choice."""
    base = default_settings()          # Core 1.2.0: a shared default is not "changed" either
    S = dict(base)
    S.update(settings or {})
    for k in WINDOW_KEYS:
        v = S.get(k)
        if k == "chain":
            v = ",".join(v or [])
        d = base.get(k)
        if k == "chain":
            d = ",".join(d or [])
        if v in (None, "") or (not defaults and v == d
                                 and sf.values.get((PLUGIN_KEY, "window", k)) in (None, "")):
            sf.set(PLUGIN_KEY, "window", k, None)
        else:
            sf.set(PLUGIN_KEY, "window", k, v)
    return sf


def write_run_settings(work, settings, log=None):
    """<work>/settings_used.xlsx: the settings file this run used (its values plus the window's
    choices), as the record a reviewer can open in Excel. Returns the path or ''."""
    from ..damsuite import settings as DS
    sf_path = (settings or {}).get("settings_file") or DS.current_path()
    sf = None
    if sf_path and os.path.isfile(sf_path):
        try:
            sf = DS.Settings.load(sf_path)
        except DS.SettingsError:
            sf = None
    if sf is None:
        sf = DS.Settings()
    window_settings_to(sf, settings)
    sf.meta["note"] = "written by the run that started {}; source file: {}".format(
        __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M"), sf_path or "(none: the tools' defaults)")
    out = os.path.join(work, RUN_SETTINGS)
    try:
        from ..damsuite import versions as vs
        sf.save(out, name=sf.meta.get("name") or "settings used", versions={PLUGIN_KEY: vs.RELEASE.get(PLUGIN_KEY, "")})
    except Exception as e:                                       # noqa
        if log:
            log("settings record not written: {}".format(e))
        return ""
    if log:
        log("settings used: {}".format(out))
    return out


def algorithm_id(step):
    return "{}:{}".format(PROVIDER, ALG[step])


# ---------------------------------------------------------------- results --
PARAM_LABEL = {"OUTP": "breach points", "OUTL": "flow arrows", "IMP": "impacted features",
               "OUTX": "water bodies not written", "CREST": "crest line"}


def result_layers(work):
    """[(title, path)] of the results that exist, in workflow order (for 'Add to the project').
    Not step 0 (its package holds many layers and is an input) nor the folders of steps 2 and 10."""
    rows = []
    for key in KEYS:
        if key in ("0", "2", "10", "11", "12", "14", "15", "17"):
            continue
        for param in LAYOUT[key]:
            if param in ("OUT", "OUTP", "OUTL", "OUTX", "IMP", "CREST") and exists(work, key, param):
                rows.append(("{} - {}".format(key, TITLE[key]) + (
                    "" if param == "OUT" else " ({})".format(PARAM_LABEL.get(param, param))),
                    path(work, key, param)))
    return rows


def review_text(row):
    """Why the report flags this summary.csv row for review ("" when it does not). Tool 10 writes
    the reasons as text; a bare yes / 1 (a hand-made file) counts too."""
    text = str(row.get("review") or "").strip()
    if text.lower() in ("", "0", "no", "n", "false"):
        return ""
    return "in the report's review queue" if text.lower() in ("1", "yes", "y", "true") else text


def summary_counts(work):
    """{'dams': n, 'High': n, ..., 'review': n} from <work>/10_reports/summary.csv; None when
    the report has not been written. Class names as the file has them."""
    p = os.path.join(work, SUMMARY_CSV) if work else ""
    if not os.path.isfile(p):
        return None
    counts = {"dams": 0, "review": 0}
    try:
        with open(p, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                counts["dams"] += 1
                c = (row.get("hz_class") or "").strip() or "(none)"
                counts[c] = counts.get(c, 0) + 1
                if review_text(row):
                    counts["review"] += 1
    except (OSError, csv.Error):
        return None
    return counts


def counts_text(counts):
    if not counts:
        return "No report yet (tool 10)."
    classes = [(k, v) for k, v in counts.items() if k not in ("dams", "review")]
    order = {"High": 0, "Medium": 1, "Low": 2}
    classes.sort(key=lambda kv: (order.get(kv[0], 9), kv[0]))
    text = "{} dam(s): {}".format(counts["dams"], ", ".join("{} {}".format(v, k) for k, v in classes))
    if counts.get("review"):
        text += "; {} flagged for review".format(counts["review"])
    return text + ". Screening classes only - the Department decides."


def dam_record_text(folder):
    """One line about the dam.json records in a folder of dam folders (tool 7b / 8)."""
    if not folder or not os.path.isdir(folder):
        return "dam.json: no dams folder yet (written by tool 7b; tool 8 adds to folders that exist)"
    try:
        from ..damsuite import dam_record as DR
    except Exception:                                            # noqa
        return "dam.json: not available"
    n = 0
    steps = {}
    bad = 0
    conflicts = 0
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return "dam.json: the dams folder cannot be read"
    for name in names:
        sub = os.path.join(folder, name)
        if not os.path.isdir(sub):
            continue
        try:
            rec = DR.load(sub)
        except ValueError:
            bad += 1
            continue
        except Exception:                                        # noqa
            continue
        if rec is None:
            continue
        n += 1
        conflicts += len([c for c in rec.conflicts if not c.get("applied")])
        for step in DR.STEPS:
            if rec.latest(step):
                steps[step] = steps.get(step, 0) + 1
    if not n and not bad:
        return "dam.json: no dam folder with a record in {}".format(folder)
    text = "dam.json: {} dam(s)".format(n)
    if steps:
        text += "; " + ", ".join("{} {}".format(v, k) for k, v in steps.items())
    if conflicts:
        text += "; {} value(s) the tools did not agree on".format(conflicts)
    if bad:
        text += "; {} record(s) could not be read".format(bad)
    return text


def continue_target(work, settings, dam_id):
    """(plugin, label, why) for Continue, from dam.json.

    plugin is "runner", "hazard", or "" (the button stays grey). A file whose
    name contains "depth" is not used: a baseline or an interim raster matches
    that test too. The next step is dam_record.next_action.

    L10: resolve the dam-record path through dams_folder(work, settings) like every
    other reader, so a chosen (non-default) "Dams folder" is honoured - the hardcoded
    <work>/Dams left Continue grey with "no dam record yet" for a configured folder.
    """
    dam_id = str(dam_id or "").strip()
    if not work or not dam_id:
        return "", "Continue", ("Select a dam, or run one dam. Continue then opens "
                                "the plugin that dam needs next.")
    folder = os.path.join(dams_folder(work, settings or {}), dam_id)
    try:
        from ..damsuite import dam_record as DR
        rec = DR.load(folder) if os.path.isdir(folder) else None
    except Exception as e:
        return "", "Continue", "{}: dam.json could not be read ({}).".format(dam_id, e)
    if rec is None:
        return "", "Continue", "{} has no dam record yet. Screen it first.".format(dam_id)
    code, text = DR.next_action(rec)
    if code == "model":
        return "runner", "Continue: model {} in the Runner".format(dam_id), text
    if code in ("classify", "review", "none"):
        verb = {"classify": "classify", "review": "review"}.get(code, "open")
        return "hazard", "Continue: {} {} in Hazard".format(verb, dam_id), text
    return "", "Continue", text


# ------------------------------------------------------------ run in order --
CHAIN_SKIP = frozenset({"7b", "11", "12", "13", "14", "15", "17"})   # never chained (Runner / checks / diffs)
CHAIN_OPTIONAL = ("0", "16", "18", "6", "9", "19")  # optional steps the engineer can add to a chain
# inputs a step cannot give a meaningful result without, besides its required parameters:
# any one of the slots
NEEDS_ANY = {"1": ("dwr", "nid")}


def chain_next(work, settings, include=(), ran=()):
    """(step, problem): the next step of a run in order. Every non-optional step (and the
    optional ones in `include`) that is not done - or is out of date - in workflow order, 7b
    never, a step at most once per chain (`ran`). (None, "") when nothing is left; (None,
    text) when the next step cannot start."""
    rows = {k: state for k, _t, state, _n in statuses(work, settings, include)}
    both = "18" in include
    for key in KEYS:
        if key in CHAIN_SKIP or key in ran:
            continue
        if key in OPTIONAL and key not in include:
            continue
        if rows[key] == "done" and _done_for_chain(work, key, both):
            continue
        missing = _missing_requirements(work, key, both)
        if missing:
            return None, "step {} cannot start: it needs step {}".format(key, " and ".join(missing))
        return key, ""
    return None, ""


def chain_plan(work, settings, include=()):
    """The steps a run in order is expected to run: those not done or out of date, and every step
    that follows one of them (it is out of date once the earlier one has run again)."""
    rows = {k: state for k, _t, state, _n in statuses(work, settings, include)}
    plan = []
    both = "18" in include                               # 0.13: dams AND ponds in one folder
    for key in KEYS:
        if key in CHAIN_SKIP or (key in OPTIONAL and key not in include):
            continue
        if key in POND_COVERS and not both and (("16" in plan) or ("19" in plan)):
            continue
        if rows[key] != "done" or not _done_for_chain(work, key, both) or \
                any(r in plan for r in _flat_requirements(key)):
            plan.append(key)
    return plan


def chain_problems(step, work, settings):
    """What step `step` lacks that a chain cannot ask the engineer for: data layers
    (NEEDS_LAYER / NEEDS_ANY) that are neither chosen nor in the package."""
    labels = dict((k, l) for k, l, _p in LAYER_SLOTS)
    out = []
    for slot in NEEDS_LAYER.get(step, ()):
        if slot_source(slot, work, settings) is None:
            out.append("no {} layer".format(_phrase(labels[slot])))
    anyof = NEEDS_ANY.get(step)
    if anyof and all(slot_source(s, work, settings) is None for s in anyof):
        out.append("no {} layer".format(" layer and no ".join(_phrase(labels[s]) for s in anyof)))
    return out


def required_missing(definitions, params):
    """Labels of the required parameters a tool has no value for. `definitions`:
    [(name, description, optional, has_default, is_destination)] of the tool's parameters."""
    out = []
    for name, desc, optional, has_default, destination in definitions:
        if optional or has_default or destination:
            continue
        v = params.get(name)
        if v is None or v == "":
            out.append(desc or name)
    return out


def chain_summary(step, work, settings):
    """Lines saying which data the step will use and which it will run without, for the log
    and the confirmation before a chain starts."""
    p = defaults(step, work, settings)
    lines = []
    if step == "7":
        if p.get("BASELINE"):
            lines.append("step 7: no-breach baseline run too (ambient {:g} cfs); increment rasters".format(
                p.get("BASELINE_CFS", 0.0)))
        if p.get("BUILDINGS"):
            bld = str(p.get("BLD") or "")
            shown = os.path.basename(bld.split("|")[0]) + ("|" + bld.split("|", 1)[1] if "|" in bld else "")
            lines.append("step 7: buildings {} ({})".format(
                "raise the DEM" if p["BUILDINGS"] == 1 else "Manning's n",
                "footprints = " + shown if bld else "NO footprint layer - nothing will be done"))
    if step == "8" and p.get("INCREMENTAL"):
        lines.append("step 8: impacts counted from the incremental depth (needs step 7's baseline)")
    if step == "8" and not (p.get("ALL_DAMS") or p.get("ALL_DAMS_NID")):
        lines.append("step 8: no dam inventory - downstream dams outside this run are not checked (ND 5.3)")
    for slot, label, _pkg in LAYER_SLOTS:
        param = {"structures": "BLD", "roads": "ROADS", "rail": "RAIL", "lifelines": "LIFELINES"}.get(slot)
        if step in ("6", "8") and param:
            if param in p:
                lines.append("step {}: {} = {}".format(step, _phrase(label), os.path.basename(
                    str(p[param]).split("|")[0]) + (("|" + str(p[param]).split("|", 1)[1])
                                                     if "|" in str(p[param]) else "")))
            else:
                lines.append("step {}: no {} layer - it cannot affect the result".format(
                    step, _phrase(label)))
    return lines


SIM_FLOODED = ("ok", "cached")
SIM_LEFT_OUT = ("triage", "noflood", "excluded", "flagged")   # left out on purpose (tool 6, flags)


def triage_rows(work):
    """[(dam id, name, DWR hazard class, tri_result, tri_reason)] from step 6's output layer, or [] when it
    is not there or cannot be read (0.76.0: the Results tab shows a quick screen on its own). Pure sqlite3."""
    p = path(work, "6", "OUT") if work else ""
    if not p or not os.path.isfile(p) or os.path.getsize(p) == 0:
        return []
    try:
        con = sqlite3.connect("file:{}?mode=ro".format(p), uri=True)
    except sqlite3.Error:
        return []
    try:
        for (table,) in con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchall():
            cols = [c[1] for c in con.execute('PRAGMA table_info("{}")'.format(table.replace('"', '""')))]
            if "tri_result" not in cols:
                continue
            pick = ", ".join('"{}"'.format(c) if c in cols else "NULL"
                             for c in ("dam_id", "name", "haz_existing", "tri_result", "tri_reason"))
            return [tuple("" if v is None else str(v) for v in r)
                    for r in con.execute('SELECT {} FROM "{}"'.format(pick, table.replace('"', '""')))]
        return []
    except sqlite3.Error:
        return []
    finally:
        con.close()


def triage_text(rows):
    """One plain sentence about a quick screen: how many dams it cleared and how many need the flood
    model. '' for no rows."""
    if not rows:
        return ""
    cleared = sum(1 for r in rows if r[3].strip().lower().startswith("clear"))
    need = sum(1 for r in rows if "2d" in r[3].lower())
    other = len(rows) - cleared - need
    text = "Quick screen (step 6): {} dam(s), {} cleared, {} need the 2D flood model".format(len(rows), cleared, need)
    if other:
        text += ", {} other".format(other)
    return text + ". It is a screen, not a hazard class: the class comes from step 8 after the flood run."


def sim_rows(work):
    """[(sim_status, dam id, sim_notes)] from step 7's output layer, or None when it cannot be read (no file, not a
    GeoPackage, no sim_status field). Pure sqlite3: the chain runs off the main thread."""
    p = path(work, "7", "OUT") if work else ""
    if not p or not os.path.isfile(p) or os.path.getsize(p) == 0:
        return None
    try:
        con = sqlite3.connect("file:{}?mode=ro".format(p), uri=True)
    except sqlite3.Error:
        return None
    try:
        rows = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchall()
        for (table,) in rows:
            cols = [c[1] for c in con.execute('PRAGMA table_info("{}")'.format(table.replace('"', '""')))]
            if "sim_status" not in cols:
                continue
            idc = next((c for c in ("dam_id", "DAM_ID", "damid") if c in cols), None)
            q = 'SELECT sim_status, {}, {} FROM "{}"'.format('"{}"'.format(idc) if idc else "NULL",
                                                              '"sim_notes"' if "sim_notes" in cols else "NULL",
                                                              table.replace('"', '""'))
            return [(str(st or "FAILED"), str(did) if did is not None else "?", str(notes or ""))
                    for st, did, notes in con.execute(q)]
        return None
    except sqlite3.Error:
        return None
    finally:
        con.close()


def sim_status_counts(work):
    """{sim_status: [dam ids]} from step 7's output layer, or None when it cannot be read (no
    file, not a GeoPackage, no sim_status field)."""
    rows = sim_rows(work)
    if rows is None:
        return None
    out = {}
    for st, did, _notes in rows:
        out.setdefault(st, []).append(did)
    return out


def _not_flooded(counts):
    """{sim_status: [dam ids]} of the dams step 7 failed or skipped by mistake (not left out on purpose)."""
    return {k: v for k, v in (counts or {}).items() if k not in SIM_FLOODED + SIM_LEFT_OUT}


#: 0.66.0: sim_notes of a failure that the same run can get past later: the terrain download (core/terrain.py
#: "3DEP request failed: ...", the service's own words, a lost connection; core/errors.py's plain wording). A
#: missing hydrograph or breach point, the time limit, a terrain clip without data or an engine error fails the
#: same way every time, so it does not make step 7 run again (the chain still ends as failed and names it).
RETRY_NOTES = ("3DEP request failed", "USGS 3DEP service", "3DEP download", "urlopen error", "timed out",
               "Bad Gateway", "Service Unavailable", "Gateway Time", "Gateway Timeout", "Connection reset",
               "Connection aborted", "Connection refused", "Remote end closed", "RemoteDisconnected",
               "Temporary failure in name resolution", "nodename nor servname", "Name or service not known",
               "Network is unreachable", "getaddrinfo failed")


def failed_floods(work, retry_only=False):
    """Sorted ids of the dams whose flood failed in step 7's layer ([] when none, or no readable layer). With
    retry_only, only those a new run of step 7 can change: cancelled, or failed on the terrain download
    (RETRY_NOTES).
    0.66.0 (installer test 2026-11-30): those make step 7 show out of date, so a run in order runs it again
    (its flooded dams come back from their cached results); before, the layer on disk made step 7 count as
    done and the chain ended with the same failure every time."""
    out = []
    for st, did, notes in sim_rows(work) or ():
        if st in SIM_FLOODED + SIM_LEFT_OUT:
            continue
        if retry_only and st != "cancelled" and not any(k.lower() in notes.lower() for k in RETRY_NOTES):
            continue
        out.append(did)
    return sorted(out)


def flood_problem(work):
    """'' when step 7 flooded every dam it was meant to; else what went wrong. 0.20.4 (install
    test 2026-11-18): the chain said OK when step 7 failed for dams (or skipped them for a missing
    hydrograph or breach point), because step 7 still wrote its layer."""
    counts = sim_status_counts(work)
    if not counts:
        return ""
    total = sum(len(v) for v in counts.values())
    flooded = sum(len(counts.get(k, ())) for k in SIM_FLOODED)
    bad = _not_flooded(counts)
    nbad = sum(len(v) for v in bad.values())
    if nbad:
        ids = sorted(i for v in bad.values() for i in v)
        return "step 7 (flood) failed or was skipped for {} of {} dam(s): {}{}".format(
            nbad, total, ", ".join(ids[:12]), " ..." if len(ids) > 12 else "")
    if not flooded:
        return "step 7 (flood) flooded none of the {} dam(s) (all left out: {})".format(
            total, ", ".join("{} {}".format(k, len(v)) for k, v in sorted(counts.items())))
    return ""


class Chain(object):
    """Runs steps one after the other. The window gives `start(step, algorithm id, params,
    on_done)` which starts the tool (in the background) and calls on_done(ok, message) when it
    ends; this class decides the order, stops at the first problem and checks each step wrote its
    output. Pure Python (the tests drive it with a synchronous `start`)."""

    def __init__(self, work, get_settings, include, start, log=None, problems=None, on_end=None,
                 stop_after=None):
        self.work, self.get_settings, self.include = work, get_settings, tuple(include)
        self.stop_after = stop_after       # 0.76.0: a step key; the chain ends well before any later step
        self._start, self.log, self.problems, self.on_end = start, log or (lambda m: None), problems, on_end
        self.ran, self.active, self.current = [], False, None
        self.result = ""
        self.ok = False
        self._cancel = False

    def begin(self):
        self.ran, self.active, self.current, self.result, self.ok = [], True, None, "", False
        self._cancel = False
        self._advance()

    def cancel(self):
        self._cancel = True

    def _end(self, ok, text):
        self.active, self.ok, self.result, self.current = False, ok, text, None
        self.log(("=== " if ok else "!!! ") + text)
        if self.on_end:
            self.on_end(ok, text)

    def _advance(self):
        if self._cancel:
            return self._end(False, "Stopped by you after step(s) {}.".format(", ".join(self.ran) or "-"))
        S = self.get_settings()
        step, problem = chain_next(self.work, S, self.include, self.ran)
        if problem:
            return self._end(False, problem[0].upper() + problem[1:] + ".")
        if step is not None and self.stop_after and KEYS.index(step) > KEYS.index(self.stop_after):
            return self._end(True, "Ran step(s) {}; stopped before step {} ({}) as asked.".format(
                ", ".join(self.ran) or "none (all were done)", step, TITLE[step]))
        if step is None:
            flood = flood_problem(self.work)
            if flood:
                return self._end(False, "Ran step(s) {}, but {}. See sim_status / sim_notes in step 7's "
                                        "layer.".format(", ".join(self.ran) or "none", flood))
            return self._end(True, "Nothing left to run; ran step(s) {}.".format(
                ", ".join(self.ran) or "none (all were done)"))
        aid, params = algorithm_id(step), defaults(step, self.work, S, self.include)
        lacks = chain_problems(step, self.work, S)
        if self.problems:
            lacks += list(self.problems(step, aid, params) or [])
        if lacks:
            return self._end(False, "Step {} ({}) cannot run: {}. Choose it under Override inputs on the "
                                    "Run tab or in Settings, or open the step and fill it in.".format(
                                        step, TITLE[step], "; ".join(lacks)))
        self.current = step
        for line in chain_summary(step, self.work, S):
            self.log("    " + line)
        self.log(">>> Step {} - {}".format(step, TITLE[step]))
        if was_interrupted(self.work, step):
            gone = remove_interrupted_output(self.work, step)
            self.log("    step {} was stopped part-way in an earlier run; it runs again{}".format(
                step, " (its half-written {} was removed)".format(os.path.basename(gone)) if gone else ""))
        mark_running(self.work, step)
        self._start(step, aid, params, lambda ok, msg="", _s=step: self._finished(_s, ok, msg))

    def _finished(self, step, ok, message=""):
        if not self.active or step != self.current:
            return                                              # a late call after a stop
        if not ok:
            # the running mark stays: what the step wrote is not counted as done next time
            return self._end(False, "Step {} ({}) {}{}".format(
                step, TITLE[step], "did not finish" if not self._cancel else "was cancelled",
                ": " + message if message else "."))
        clear_running(self.work, step)
        if not is_done(self.work, step):
            return self._end(False, "Step {} ({}) finished but its output is not in the work folder "
                                    "({}).".format(step, TITLE[step], LAYOUT[step].get(
                                        DONE_MARK.get(step, "OUTDIR"), "")))
        self.ran.append(step)
        self.log("    step {} done".format(step))
        if step == "7":
            flood = flood_problem(self.work)
            if flood and "flooded none" in flood:
                return self._end(False, "Step 7 ({}) {}; nothing for the later steps to use.".format(
                    TITLE[step], flood[len("step 7 (flood) "):]))
            if flood:
                self.log("!!! " + flood + " (the chain goes on with the others and ends as failed)")
        self._advance()
