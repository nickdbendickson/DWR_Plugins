"""v3.10.16: a HEC-RAS 6.x 2D dam-breach package from a finished Runner run, ready to copy to
a Windows PC with HEC-RAS (or to the box's later Wine chain).

    <dam folder>/_breach_model/hecras/<DamID>_<YYYYMMDD>[_n]/
        <name>.prj .g01 .u01 .p01 .rasmap   the HEC-RAS project (core/hecras_model.build_model)
        GIS/Projection.prj                  the model's coordinate system
        GIS/HECRAS Layout.gpkg              the same geometry as layers, to check in QGIS
        Terrain/<name> Terrain.tif          the DEM in the model CRS and vertical units
        README_HECRAS.md                    what was built, the values and where they came from
        WINDOWS_README.txt                  plain-English steps in HEC-RAS 6.6, what to send back
        Runner_reference/                   the Runner's breach hydrograph (.u## block, CSV) and
                                            breach parameter table, for comparison
        PACKAGE_MANIFEST.json               versions, source run, every file with size and SHA-256
    <dam folder>/_breach_model/hecras/<DamID>_<YYYYMMDD>[_n].zip   the same folder, zipped

Nothing here runs HEC-RAS by default. The terrain HDF, the 2D mesh, the property tables and the
compute are made by HEC-RAS itself (WINDOWS_README.txt). The package has not been opened in
HEC-RAS when it is written: PACKAGE_MANIFEST.json says "opened_in_hecras": false.

Optional pre-built terrain: with NDBREACH_HECRAS_PREBUILD_TERRAIN=1 on a Windows box that has
HEC-RAS, build_package also runs RasProcess CreateTerrain to ship the processed
Terrain/Terrain.hdf and register it in the .rasmap, so a GUI user's FIRST Compute succeeds
(otherwise the first Compute fails "Geometry Writer Failed" / -100 with only the raw DEM). It is
a no-op when RasProcess.exe is absent, never opens or computes the project ("opened_in_hecras"
stays false), and the manifest records it as "terrain_prebuilt": true (and
"terrain_built_with": the HEC-RAS version) only when it is both built and registered, else the package ships the raw DEM alone, as without the setting.
Settings: NDBREACH_RASPROCESS (RasProcess.exe, when not in the usual install folder) and
NDBREACH_HECRAS_VC2010_DIR (a folder with the VC++ 2010 runtime DLLs, only for a PC where that
runtime is not installed).
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import uuid
import zipfile

from . import hecras
from . import hecras_model as hm
from . import hecras_windows as hw

FOLDER = "hecras"                  # under <dam folder>/_breach_model/
README = "WINDOWS_README.txt"
MANIFEST = "PACKAGE_MANIFEST.json"
REFERENCE = "Runner_reference"


def _safe(s):
    s = re.sub(r"[^\w\- ]+", "_", str(s)).strip().replace(" ", "_")
    return s or "dam"


def package_folder(dam_folder, dam_id, out_root=None, when=None):
    """A new folder <root>/<DamID>_<YYYYMMDD>, with _2, _3 ... when that exists already."""
    root = out_root or os.path.join(dam_folder, hecras.MODEL_FOLDER, FOLDER)
    day = (when or datetime.date.today()).strftime("%Y%m%d")
    base = "{}_{}".format(_safe(dam_id), day)
    path, n = os.path.join(root, base), 1
    while os.path.exists(path) or os.path.exists(path + ".zip"):
        n += 1
        path = os.path.join(root, "{}_{}".format(base, n))
    return path


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _files(folder):
    out = []
    for root, _d, files in os.walk(folder):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            out.append(os.path.relpath(p, folder).replace(os.sep, "/"))
    return sorted(out)


def _time_step_words(info):
    """v3.10.17: the plan's time step in words (adaptive since 3.10.16 / #72)."""
    ts = info.get("time_step") or {}
    if not ts.get("adaptive"):
        return "a fixed {} time step".format(info["comp_interval"])
    return ("an adjustable time step: base {}, Courant {:g} to {:g}, halved up to {} times and "
            "doubled up to {} times".format(info["comp_interval"], float(ts.get("min") or 0),
                                            float(ts.get("max") or 0),
                                            int(ts.get("max_halving") or 0),
                                            int(ts.get("max_doubling") or 0)))


def windows_readme(m, info, notes, version, run_tool, terrain_prebuilt=""):
    """The plain-English steps (CRLF, so Notepad shows the lines).

    When terrain_prebuilt is set ("HEC-RAS 7.0.2", what made it) the package already ships the
    processed Terrain\\Terrain.hdf (registered in the .rasmap), so the manual "create terrain / associate geometry" steps become
    a fallback and the folder listing names the .hdf too; otherwise the text is unchanged."""
    u = info["len_name"]
    b = info["breach"]
    res2d = getattr(m, "reservoir_mode", "storage_area") == "2d"         # 3.116.0
    vunits = "feet" if u == "ft" else "meters"
    # a terrain made by another version than the 6.6 these steps are written for: open it there
    other = terrain_prebuilt if terrain_prebuilt not in ("", "HEC-RAS 6.6") else ""
    if other == "HEC-RAS":                                       # version not known
        other = "the HEC-RAS version that made the terrain"
    # 3.x: terrain-dependent lines, switched on whether the terrain was pre-built at export.
    terrain_files_line = "  Terrain\\{}.tif   ground elevations in {}, {:g} {} cells".format(
        m.terrain_name, u, info["terrain_cell"], u)
    if terrain_prebuilt:
        terrain_files_line += ("\r\n  Terrain\\Terrain.hdf   the processed terrain, already built "
                               "and set in RAS Mapper (ready to Compute)")
        step_terrain = "\r\n".join([
            "4. The terrain is already built (Terrain\\Terrain.hdf, made by {}) and set in".format(
                terrain_prebuilt),
            "   this project's RAS Mapper, so SKIP creating it. (If RAS Mapper shows no terrain, or",
            "   your HEC-RAS version does not accept it: close HEC-RAS, delete the files whose names",
            "   start with 'Terrain.' in the Terrain folder, then Project > Create a",
            "   New RAS Terrain, add Terrain\\{}.tif, set the vertical units to {} if asked,".format(
                m.terrain_name, vunits),
            "   save it in the Terrain folder, and click Create.)",
            "5. The geometry uses that terrain automatically (it is the only one), so you do not",
            "   need to associate it by hand. (If HEC-RAS reports 'No terrain associated',",
            "   right-click Geometries > {} > Manage Geometry Associations and pick it.)".format(
                m.name),
        ])
    else:
        step_terrain = "\r\n".join([
            "4. Make the terrain: Project > Create a New RAS Terrain. Add",
            "   Terrain\\{}.tif, set the vertical units to {} if asked,".format(m.terrain_name,
                                                                             vunits),
            "   save the terrain in the Terrain folder, and click Create.",
            "5. Connect the geometry to the terrain: right-click Geometries > {} >".format(m.name),
            "   Manage Geometry Associations (in 6.6 also under Geometry > Associations),",
            "   and choose the new terrain.",
        ])
    L = [
        "HEC-RAS 2D DAM-BREACH MODEL - {}".format(m.title),
        "Built by DamSafety Runner {} from the run made with {}.".format(version, run_tool),
        "",
        "READ THIS FIRST",
        "- This model was written by the plugin. It has NOT yet been opened in HEC-RAS.",
        "  The files follow HEC's own example projects line by line, but HEC-RAS may still",
        "  report problems. Please send back what it says (step 8).",
        "- The values are the plugin's screening estimates (breach size and timing from",
        "  regression equations, one Manning's n, a reservoir storage law). Review them before",
        "  using the results for anything official.",
        "- Tested target: HEC-RAS 6.6 on Windows. Other 6.x versions should open it and",
        "  upgrade the files; 7.x and HEC-RAS 2025 were not considered.",
    ] + ([
        "- BUT the terrain in this package was made by {}.".format(terrain_prebuilt),
        "  Open the package in that version. Opening this terrain in another version has not",
        "  been tried; to use 6.6, make the terrain again there (step 4).",
    ] if other else []) + [
        "",
        "WHAT IS IN THE FOLDER",
        "  {0}.prj   the HEC-RAS project - open this one".format(m.name),
        ("  {0}.g01   geometry: 2D area '{1}' with the reservoir in it ({2:,} cells of {3:g} {4}),"
         if res2d else
         "  {0}.g01   geometry: reservoir storage area, 2D area '{1}' ({2:,} cells of {3:g} {4}),"
         ).format(m.name, hm.AREA_NAME, info["cells"], info["cell"], u),
        "            the dam connection with the breach, the downstream boundary line" +
        (", the IC point" if res2d else ""),
        ("  {0}.u01   unsteady flow: the reservoir's starting level at the IC point, normal depth"
         if res2d else
         "  {0}.u01   unsteady flow: starting reservoir level, inflow, normal depth").format(
            m.name),
        "  {0}.p01   plan: {1:g} hours, {2} time step, {3}".format(
            m.name, info["sim_hours"], info["comp_interval"], info["equation"]),
        "  {0}.rasmap   RAS Mapper settings (projection, geometry)".format(m.name),
        "  GIS\\Projection.prj   coordinate system {}".format(info["crs"]),
        "  GIS\\HECRAS Layout.gpkg   the same geometry as GIS layers (for QGIS)",
        terrain_files_line,
        "  README_HECRAS.md   every value and where it came from",
        "  Runner_reference\\   the plugin's own breach hydrograph and breach table",
        "",
        "STEPS IN HEC-RAS (WINDOWS; the menu names are those of 6.6)" if other else
        "STEPS IN HEC-RAS 6.6 (WINDOWS)",
        "1. Copy the whole folder (or unzip the .zip) to a local drive, for example",
        "   C:\\HEC_Models\\{}\\. Keep the folder structure. Avoid OneDrive/network folders.".format(
            m.name),
        "2. Start {}. File > Open Project... and pick {}.prj.".format(
            other or "HEC-RAS 6.6", m.name),
        "   If HEC-RAS asks to convert or upgrade the files, say yes.",
        "3. Open RAS Mapper (the globe button). If it asks for a projection, choose",
        "   GIS\\Projection.prj in this folder. (Or: Project > Set Projection.)",
        step_terrain,
        "6. Build the 2D mesh: in RAS Mapper turn on editing for the geometry, right-click the",
        "   2D Flow Area '{}' > Edit 2D Area Properties > Generate Computation Points".format(hm.AREA_NAME),
        "   ONLY if you want another cell size (the points are already there, {}; generating".format(
            "{:,} points from gmsh".format(info["cells"])
            if (info.get("mesh_seeds") or {}).get("used") == "gmsh"
            else "{:g} {}".format(info["cell"], u)),
        "   new ones also removes the breakline point pairs; re-enforce the breaklines then).",
        "   Stop editing and save. Then Geometry > Compute Property Tables (right-click the",
        "   geometry). Note every message HEC-RAS shows about the mesh.",
        "7. Run: in the main HEC-RAS window, Run > Unsteady Flow Analysis. Pick plan '{}',".format(
            m.title),
        "   tick Geometry Preprocessor, Unsteady Flow Simulation and Post Processor, and Compute.",
        (("   The plan breaches the dam at 0:00, after a {:g} h 2D warm-up that HEC-RAS runs "
          "before t = 0.".format(m.ic_time_hr) if m.ic_time_hr else
          "   The plan breaches the dam at 0:00 (no 2D warm-up).")
         if b.get("start_mode") == "time" and not b.get("start_hr") else
         "   The plan breaches the dam at {:g} h (a set time, after a quiet warm-up).".format(
            b.get("start_hr") or 0.0) if b.get("start_mode") == "time" else
         "   The plan breaches the dam at {:.2f} {} (water level in the reservoir).".format(
             b["trigger_wse"], u)),
        "   Dam results: the breach flow is the connection's 'Breach Flow' (Breaching",
        "   Variables). Do not use Total Flow - Weir Flow: HEC-RAS counts the breach inside",
        "   Weir Flow, so that is 0. The spillway flow is Total Flow - Breach Flow.",
        "8. SEND BACK (zip them, or the whole folder):",
        "   - {}.p01.hdf (the results; it appears after a run, even a failed one)".format(m.name),
        "   - the computation messages: the text in the Unsteady Flow Analysis window after",
        "     the run (copy it into a .txt file), and {}.p01.computeMsgs.txt if it exists".format(
            m.name),
        "   - {}.g01 and {}.p01 as HEC-RAS saved them (so the plugin can see what".format(m.name, m.name),
        "     HEC-RAS changed)",
        "   - screenshots of any error or warning windows, and of the mesh near the dam",
        "",
        "IF SOMETHING GOES WRONG",
        "- 'No terrain associated' or property tables fail: redo steps 4-5 and keep the terrain",
        "  inside this project's Terrain folder.",
        "- Mesh errors (cells with too many faces, points outside the area): in RAS Mapper move",
        "  or delete the reported points, or regenerate the points at a different cell size,",
        "  then Compute Property Tables again.",
        "- The run is very slow or unstable: the plan uses {}. See the plan's".format(
            _time_step_words(info)),
        "  Computation Options > Time step (adjustable, based on the Courant number).",
        "- Anything else: stop and send back what you have (step 8).",
        "",
        "NOT VERIFIED YET",
        "- The files have not been opened in HEC-RAS; the dam connection, the breach and the",
        "  culvert/bridge connections (if any) follow HEC's example files but are untested.",
        ("- The spillway is a notch in the dam weir (crest {:.2f} {}, {:g} {} wide); outlets "
         "are not modelled.".format(info["spillway"]["crest"], u, info["spillway"]["width"], u)
         if info.get("spillway") else
         "- Spillways and outlets are not in the dam connection (the dam is a weir at its top)."),
        "- DEM edits the Runner made (channels, culvert burns, buildings) are not in the terrain.",
        "- The vertical datum is the DEM's own (for 3DEP / ND LiDAR: NAVD88); the top of dam",
        "  must be in that datum.",
        "- " + hm.BREACH_SHAPE_NOTE,
        "",
    ]
    if notes:
        L += ["NOTES FROM THE BUILD"] + ["- " + n for n in notes] + [""]
    return "\r\n".join(L)


REFERENCE_ON_HEC_BREACH = "Plugin hydrograph on the HEC-RAS breach.csv"


def write_plugin_reference(pref, folder):
    """v3.10.22: the plugin's breach routing on the plan's breach (hecras_model.plugin_reference)
    as a CSV: time from the breach start, time in the HEC-RAS plan, cfs."""
    if not pref:
        return None
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, REFERENCE_ON_HEC_BREACH)
    t, q, t0 = pref["t_hr"], pref["q_cfs"], float(pref.get("start_hr") or 0.0)
    step = max(1, len(t) // 2000)
    idx = sorted(set(list(range(0, len(t), step)) + [int(q.argmax()), len(t) - 1]))
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("# The plugin's breach routing (Runner core/breach.py) with the HEC-RAS plan's "
                "breach: bottom {} ft, average width {} ft, side slope {}, formation {} h. "
                "Peak {} cfs. Compare with HEC-RAS's own 'Breach Flow' of connection 'Dam' "
                "(Breaching Variables; hecras.connection_timeseries 'breach_flow'), not Total "
                "- Weir: HEC-RAS counts the breach inside Weir Flow.\n".format(pref["bottom_ft"], pref["avg_width_ft"],
                                             pref["side_slope"], pref["formation_hr"],
                                             pref["peak_cfs"]))
        f.write("time_from_breach_hr,time_in_plan_hr,flow_cfs\n")
        for i in idx:
            f.write("{:.4f},{:.4f},{:.1f}\n".format(t[i], t[i] + t0, q[i]))
    return path


def _run_manifest_sha(dam_folder):
    """manifest_sha256 of the dam's run_manifest.json, or None (no manifest, unreadable)."""
    try:
        from . import provenance
        p = os.path.join(dam_folder, hecras.MODEL_FOLDER, provenance.MANIFEST_NAME)
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("manifest_sha256")
    except Exception:                                            # noqa
        return None


PREBUILD_TERRAIN_ENV = "NDBREACH_HECRAS_PREBUILD_TERRAIN"         # "1" to enable (Windows + HEC-RAS)
VC2010_DIR_ENV = "NDBREACH_HECRAS_VC2010_DIR"    # optional folder put first on RasProcess's PATH
PREBUILD_TIMEOUT_S = 1800.0


def _rasprocess_exe(log):
    """RasProcess.exe for the terrain pre-build: NDBREACH_RASPROCESS when set (no fallback when it
    is wrong: another version's terrain is not what was asked for), else the newest of the known
    HEC-RAS installs. Returns a path or None."""
    cand = (os.environ.get("NDBREACH_RASPROCESS") or "").strip()
    if cand:
        if os.path.isfile(cand):
            return cand
        log("terrain pre-build skipped: NDBREACH_RASPROCESS={} is not a file (give the full path "
            "of RasProcess.exe); the package ships the raw DEM only.".format(cand))
        return None
    for ver in ("7.0.2", "6.6", "6.5", "6.4.1", "6.3.1"):
        p = os.path.join(r"C:\Program Files (x86)\HEC\HEC-RAS", ver, "RasProcess.exe")
        if os.path.isfile(p):
            return p
    log("terrain pre-build skipped: RasProcess.exe not found (set NDBREACH_RASPROCESS or install "
        "HEC-RAS); the package ships the raw DEM only.")
    return None


def _hecras_label(rasprocess):
    """'HEC-RAS 7.0.2' from ...\\HEC-RAS\\7.0.2\\RasProcess.exe; 'HEC-RAS' when the folder is not
    named after a version."""
    ver = os.path.basename(os.path.dirname(rasprocess))
    return "HEC-RAS " + ver if re.match(r"\d+(\.\d+)+$", ver) else "HEC-RAS"


def _rasprocess_env(rasprocess, log):
    """The environment for RasProcess.exe: this one without the GDAL, PROJ and Python settings of
    QGIS (with those RasProcess can write a Terrain.hdf with nothing in it and still return 0), HEC-RAS's
    own GDAL data folder, its GDAL programs ahead of QGIS's on PATH, no GDAL .aux.xml files, and
    the folder in NDBREACH_HECRAS_VC2010_DIR (if set) first on PATH."""
    env = dict(os.environ)
    for k in ("GDAL_DATA", "GDAL_DRIVER_PATH", "GDAL_SKIP", "PROJ_DATA", "PROJ_LIB",
              "PROJ_NETWORK", "PYTHONPATH", "PYTHONHOME"):
        env.pop(k, None)
    ras = os.path.dirname(rasprocess)
    data = os.path.join(ras, "GDAL", "common", "data")
    if os.path.isdir(data):
        env["GDAL_DATA"] = env["PROJ_DATA"] = env["PROJ_LIB"] = data
    gdal_bin = os.path.join(ras, "GDAL", "bin64")
    if os.path.isdir(gdal_bin):
        env["PATH"] = os.pathsep.join([ras, gdal_bin, env.get("PATH", "")])
    env["GDAL_PAM_ENABLED"] = "NO"
    vc = (env.get(VC2010_DIR_ENV) or "").strip()
    if vc and os.path.isdir(vc):
        env["PATH"] = vc + os.pathsep + env.get("PATH", "")
    elif vc:
        log("terrain pre-build: {}={} is not a folder; ignoring it.".format(VC2010_DIR_ENV, vc))
    return env


def _said(r):
    """': <the end of what the process printed>', or '' when it printed nothing."""
    parts = [b.decode("utf-8", "replace") if isinstance(b, bytes) else b
             for b in (r.stdout, r.stderr) if b]
    text = " ".join(" ".join(parts).split())
    return ": " + ("..." + text[-400:] if len(text) > 400 else text) if text else ""


def _terrain_datasets(path):
    """How many datasets a terrain HDF holds under /Terrain, read with h5py or else GDAL. Raises
    when the file is not readable HDF5, has no /Terrain, or neither reader is installed."""
    try:
        import h5py
    except Exception:                    # noqa  (ValueError when built for another numpy)
        h5py = None
    if h5py is not None:
        found = []
        with h5py.File(path, "r") as f:
            f["Terrain"].visititems(
                lambda name, o: found.append(name) if isinstance(o, h5py.Dataset) else None)
        return len(found)
    try:
        from osgeo import gdal
    except Exception:                                               # noqa
        gdal = None
    if gdal is None or gdal.GetDriverByName("HDF5") is None:
        raise RuntimeError("neither h5py nor GDAL's HDF5 driver is installed")

    def count(group):
        return len(group.GetMDArrayNames() or []) + sum(
            count(group.OpenGroup(n)) for n in group.GetGroupNames() or [])
    ds = gdal.OpenEx(path, gdal.OF_MULTIDIM_RASTER)
    terrain = ds.GetRootGroup().OpenGroup("Terrain") if ds is not None else None
    if terrain is None:
        raise RuntimeError("not an HDF5 file with a /Terrain group")
    return count(terrain)


def _check_built_terrain(out_hdf, said=""):
    """Raises unless RasProcess left a terrain HEC-RAS can use. Exit code 0 is no proof:
    RasProcess 7.0.2 returns it for a missing input file, and a run that fails while it puts the
    HDF together leaves a small valid HDF5 file with an empty /Terrain group."""
    if not (os.path.isfile(out_hdf) and os.path.getsize(out_hdf) > 0):
        raise RuntimeError("RasProcess made no Terrain.hdf" + said)
    folder = os.path.dirname(out_hdf)
    if not any(fn.startswith("Terrain.") and fn.lower().endswith(".tif") and
               os.path.getsize(os.path.join(folder, fn)) > 0 for fn in os.listdir(folder)):
        raise RuntimeError("RasProcess made no Terrain.*.tif beside Terrain.hdf" + said)
    n, error = 0, None
    try:
        n = _terrain_datasets(out_hdf)
    except Exception as e:                                          # noqa
        error = str(e) or type(e).__name__
    # raised here, not in the except: the reader's own error keeps the file open while it lives,
    # and Windows cannot delete an open file
    if error is not None:
        raise RuntimeError("Terrain.hdf could not be checked ({}){}".format(error, said))
    if not n:
        raise RuntimeError("RasProcess made a Terrain.hdf with no terrain in it ({:,} bytes){}".format(
            os.path.getsize(out_hdf), said))


def _register_terrain(rasmaps):
    """Points every .rasmap at Terrain/Terrain.hdf, or raises with all of them as they were."""
    from .hecras_engine import write_rasmap_terrain
    before = {}
    try:
        for p in rasmaps:
            with open(p, "rb") as f:
                before[p] = f.read()
            write_rasmap_terrain(p)
            with open(p, "rb") as f:
                # the patcher leaves a .rasmap that already has some other terrain layer alone
                if b"Terrain\\Terrain.hdf" not in f.read():
                    raise ValueError("{} still names another terrain".format(os.path.basename(p)))
    except Exception as e:                                          # noqa
        for p, data in before.items():
            with open(p, "wb") as f:
                f.write(data)
        raise RuntimeError("Terrain.hdf could not be registered in the .rasmap ({})".format(e))


def prebuild_terrain(folder, model, units_ft=True, log=None):
    """Build Terrain/Terrain.hdf with RasProcess CreateTerrain and register it in the .rasmap,
    so a GUI user's FIRST Compute succeeds (without it the first Compute fails "Geometry Writer
    Failed" / -100, because only the raw DEM ships and there is no terrain to sample).

    Windows + HEC-RAS only and strictly optional. Returns what made the terrain ("HEC-RAS 7.0.2")
    only when it is built AND registered; otherwise "", never an exception. RasProcess writes to a temporary folder next
    to the package and the files move into Terrain/ only when it succeeded, so a failure leaves
    the raw DEM and the WINDOWS_README manual terrain steps, with no half-made Terrain.hdf in the
    way of step 4. Does NOT open or compute the project. Must be called AFTER
    hecras_terrain_crs.check_package (that checks every Terrain/*.tif; the processed sidecar this
    writes is made by HEC-RAS from the already-checked raw DEM and need not be re-checked)."""
    log = log or (lambda m: None)
    rp = _rasprocess_exe(log)
    if not rp:
        return ""
    folder = os.path.abspath(folder)
    terrain_dir = os.path.join(folder, "Terrain")
    prj = os.path.join(folder, "GIS", "Projection.prj")
    if not (os.path.isdir(terrain_dir) and os.path.isfile(prj)):
        log("terrain pre-build skipped: Terrain/ or GIS/Projection.prj missing.")
        return ""
    rasmaps = [os.path.join(folder, fn) for fn in sorted(os.listdir(folder))
               if fn.lower().endswith(".rasmap")]
    if not rasmaps:
        log("terrain pre-build skipped: no .rasmap to register the terrain in.")
        return ""
    # the raw DEM tif(s); exclude any already-processed 'Terrain.*' outputs
    tifs = [os.path.join(terrain_dir, fn) for fn in sorted(os.listdir(terrain_dir))
            if fn.lower().endswith(".tif") and not fn.startswith("Terrain.")]
    if not tifs:
        log("terrain pre-build skipped: no input DEM .tif under Terrain/.")
        return ""
    moved = []
    try:
        # next to the package, so on its drive: the terrain HDF records its .tif's file times, a
        # rename keeps them; the files name each other without a folder, so they can be moved.
        # Not tempfile.mkdtemp: its folder is private to this user, and on Windows the files keep
        # that after the move, so nobody else could read the package's terrain.
        tmp = os.path.join(os.path.dirname(folder), "terrain_prebuild_" + uuid.uuid4().hex[:12])
        os.mkdir(tmp)
        try:
            out_hdf = os.path.join(tmp, "Terrain.hdf")
            # _popen_run stops the gdal_*.exe children too when the time is up
            r = hw._popen_run(
                [rp, "CreateTerrain", "units=" + ("Feet" if units_ft else "Meters"),
                 "stitch=true", "prj=" + prj, "out=" + out_hdf] + tifs,
                cwd=folder, timeout=PREBUILD_TIMEOUT_S, text=False, env=_rasprocess_env(rp, log))
            if r.returncode:
                raise RuntimeError("RasProcess ended with exit code {}{}".format(
                    r.returncode, _said(r)))
            _check_built_terrain(out_hdf, _said(r))
            size = os.path.getsize(out_hdf)
            for fn in sorted(os.listdir(tmp)):
                os.replace(os.path.join(tmp, fn), os.path.join(terrain_dir, fn))
                moved.append(fn)
            _register_terrain(rasmaps)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            if os.path.exists(tmp):
                log("terrain pre-build: could not delete the temporary folder {}; it is not part "
                    "of the package and can be deleted.".format(tmp))
    except Exception as e:                                          # noqa
        left = []
        for fn in moved:
            try:
                os.remove(os.path.join(terrain_dir, fn))
            except OSError:
                left.append("Terrain/" + fn)
        log("terrain pre-build failed: {}. {}".format(
            str(e) or type(e).__name__,
            "The package still holds {}, which could not be deleted: delete before making the "
            "terrain by hand.".format(", ".join(left)) if left else
            "The package ships the raw DEM only."))
        return ""
    log("terrain pre-built with {}: Terrain/Terrain.hdf ({:,} bytes) registered in the .rasmap; "
        "the model Computes on the first try.".format(rp, size))
    return _hecras_label(rp)


def _readme_terrain_ready(folder, made_by):
    """README_HECRAS.md is written with the model, before the terrain pre-build: say under its
    'Steps left to do' heading that the two terrain steps are done."""
    p = os.path.join(folder, "README_HECRAS.md")
    with open(p, encoding="utf-8", newline="") as f:
        t = f.read()
    nl = "\r\n" if "\r\n" in t else "\n"
    head = hm.README_STEPS_HEADING + nl
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(t.replace(head, head + nl + "**The terrain is already built** "
                          "(`Terrain/Terrain.hdf`, made by {}) and set in the `.rasmap`: skip "
                          "steps 2 and 3. Open the project in the version that made it. If your "
                          "HEC-RAS version does not accept it, delete the "
                          "`Terrain/Terrain.*` files and do them.".format(made_by) + nl, 1))


def build_package(dam_folder, out_root=None, dt_min=hecras.DEFAULT_STEP_MIN, crs=None,
                  options=None, dem_path=None, log=None, progress=None, when=None,
                  make_zip=True):
    """Builds the package (see the module docstring). Returns {"folder", "zip", "model",
    "info", "notes", "manifest"}. Raises hecras_model.HecRasModelError / hecras.HecRasError
    with a plain reason when the run cannot give a model."""
    log = log or (lambda m: None)
    hy, dam, params = hecras.load_run(dam_folder)
    with open(os.path.join(dam_folder, hecras.MODEL_FOLDER, hecras.RUN_REPORT_JSON),
              encoding="utf-8") as f:
        report = json.load(f)
    folder = package_folder(dam_folder, dam.dam_id, out_root, when)
    os.makedirs(folder)
    # 3.120.0: the package keeps its checks in its own manifest and README; the source run's
    # run_report.json is left as it is (record_run=True records them there too)
    bopts = dict(options or {})
    bopts.setdefault("record_run", False)
    try:
        r = hm.build_model(dam_folder, out_folder=folder, dem_path=dem_path, crs=crs,
                           options=bopts, log=log, progress=progress)
    except Exception:
        # leave no half package behind
        shutil.rmtree(folder, ignore_errors=True)
        raise
    ref = os.path.join(folder, REFERENCE)
    h = hecras.write_hydrograph_files(hy, ref, dt_min)
    hecras.write_breach_table(dam, params, ref, peak_cfs=params.get("peak_cfs"),
                              notes=h["info"]["notes"])
    write_plugin_reference(r.get("plugin_reference"), ref)
    from .damjson import plugin_version
    version = plugin_version()
    run_tool = report.get("tool") or "the Runner"
    # v3.10.56: before the manifest and the zip, the terrain GeoTIFF must still carry the
    # package's EPSG code and unit (GIS/Projection.prj); no half package is left behind
    from . import hecras_terrain_crs as htc
    try:
        htc.check_package(folder)
    except htc.TerrainCRSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    # v3.x (opt-in, Windows + HEC-RAS only): pre-build the processed terrain AFTER the CRS check
    # (which validates only the raw DEM) so a GUI user Computes on the first try. A no-op unless
    # NDBREACH_HECRAS_PREBUILD_TERRAIN=1 and RasProcess.exe is present; never fails the package.
    terrain_prebuilt = ""
    if os.environ.get(PREBUILD_TERRAIN_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        terrain_prebuilt = prebuild_terrain(
            folder, r["model"], units_ft=(r["info"].get("len_name", "ft") == "ft"), log=log)
        if terrain_prebuilt:
            _readme_terrain_ready(folder, terrain_prebuilt)
    # v3.x: write the WINDOWS_README here (after the optional terrain pre-build) so its terrain
    # steps match what shipped - manual create/associate when not pre-built, "already built" when
    # it was - while still landing before _files()/the manifest/the zip.
    with open(os.path.join(folder, README), "w", encoding="utf-8", newline="") as f:
        f.write(windows_readme(r["model"], r["info"], r["notes"], version, run_tool,
                               terrain_prebuilt=terrain_prebuilt))
    files = _files(folder)
    man = {"format": "damsafety_runner/hecras_package", "format_version": 1,
           "built_by": "DamSafety Runner {}".format(version),
           "built": datetime.datetime.now().isoformat(timespec="seconds"),
           "source_run": {"dam_folder": os.path.abspath(dam_folder), "tool": run_tool,
                          "run_started": report.get("run_started"),
                          "scenario": report.get("scenario"),
                          # 3.123.0: which run_manifest.json (its own digest) the package is from
                          "run_manifest_sha256": _run_manifest_sha(dam_folder)},
           "hecras_target": "HEC-RAS 6.6 (Windows)", "opened_in_hecras": False,
           "terrain_prebuilt": bool(terrain_prebuilt),
           **({"terrain_built_with": terrain_prebuilt} if terrain_prebuilt else {}),
           "project": r["model"].name + ".prj",
           "crs": r["info"]["crs"], "units": r["info"]["units"],
           "cells": r["info"]["cells"], "cell": r["info"]["cell"],
           "dam_line": r["info"]["dam_line"], "notes": r["notes"],
           # v3.10.17: site checks, simulation window and the breach-shape caveat
           "site_checks": r["info"].get("site"), "sim_hours": r["info"]["sim_hours"],
           "sim_how": r["info"].get("sim_how"), "dam_line_how": r["info"].get("dam_line_how"),
           "time_step": r["info"].get("time_step"),
           # v3.10.22
           "breach_start": r["info"].get("breach_start"),
           "hec_breach_mode": r["info"].get("hec_breach_mode"),
           "failure_mode_in_plan": r["info"]["breach"].get("hec_mode"),
           "spillway": r["info"].get("spillway"), "tolerances": r["info"].get("tolerances"),
           "mesh_seeds": {k: v for k, v in (r["info"].get("mesh_seeds") or {}).items()
                          if k != "gmsh_stats"},
           "plugin_reference": r["info"].get("plugin_reference"),
           "breaklines": r["info"].get("breaklines"),
           "dam_axis": {k: v for k, v in (r["info"].get("dam_axis") or {}).items()
                        if k != "raw_line"},
           "breach_shape_note": hm.BREACH_SHAPE_NOTE,
           "files": [{"path": p, "bytes": os.path.getsize(os.path.join(folder, p)),
                      "sha256": _sha256(os.path.join(folder, p))} for p in files]}
    with open(os.path.join(folder, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    zpath = None
    if make_zip:
        zpath = folder + ".zip"
        top = os.path.basename(folder)
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for p in _files(folder):
                z.write(os.path.join(folder, p), top + "/" + p)
    log("HEC-RAS package: {}{}".format(folder, " and {}".format(zpath) if zpath else ""))
    return {"folder": folder, "zip": zpath, "model": r["model"], "info": r["info"],
            "notes": r["notes"], "manifest": man}
