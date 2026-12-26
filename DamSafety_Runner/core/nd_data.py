"""North Dakota data conventions: land-cover roughness, dam-inventory field
names, the per-dam input folder, and where the models are installed.

Nothing here needs a network; it works on the local files the user has.
"""
import glob
import json
import os
import re
import shutil
import subprocess

# Windows: no console window for a child program (QGIS is a GUI program, so each console
# program it starts opens its own window, and closing that window kills the run)
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}   # CREATE_NO_WINDOW

# --------------------------------------------------------------------------------------
# NLCD land cover -> Manning's n (floodplain, shallow flow)
# --------------------------------------------------------------------------------------
# Typical values for overland flow drawn from the usual hydraulic references
# (Chow 1959; HEC-RAS 2D manual, Table 3-1 land-cover mapping; Kalyanapu et al.
# 2009). They are starting points: calibrate against a known flood where you
# can, and change any of them with the `overrides` argument or in the tool.
NLCD_N = {
    11: 0.035,   # open water
    12: 0.030,   # perennial ice / snow
    21: 0.035,   # developed, open space (lawns, parks)
    22: 0.080,   # developed, low intensity
    23: 0.100,   # developed, medium intensity
    24: 0.150,   # developed, high intensity
    31: 0.030,   # barren land
    41: 0.100,   # deciduous forest
    42: 0.110,   # evergreen forest
    43: 0.100,   # mixed forest
    51: 0.050,   # dwarf scrub
    52: 0.050,   # shrub / scrub
    71: 0.035,   # grassland / herbaceous
    72: 0.035,   # sedge / herbaceous
    73: 0.030,   # lichens
    74: 0.030,   # moss
    81: 0.035,   # pasture / hay
    82: 0.040,   # cultivated crops
    90: 0.100,   # woody wetlands
    95: 0.070,   # emergent herbaceous wetlands
}

NLCD_NAMES = {
    11: "Open water", 12: "Perennial ice/snow", 21: "Developed, open space",
    22: "Developed, low intensity", 23: "Developed, medium intensity",
    24: "Developed, high intensity", 31: "Barren land", 41: "Deciduous forest",
    42: "Evergreen forest", 43: "Mixed forest", 51: "Dwarf scrub", 52: "Shrub/scrub",
    71: "Grassland/herbaceous", 72: "Sedge/herbaceous", 73: "Lichens", 74: "Moss",
    81: "Pasture/hay", 82: "Cultivated crops", 90: "Woody wetlands",
    95: "Emergent herbaceous wetlands"}


def manning_lut(overrides=None, default=0.05):
    """{NLCD code: n}; `overrides` may be a dict or a JSON string of one."""
    lut = dict(NLCD_N)
    if isinstance(overrides, str) and overrides.strip():
        try:
            overrides = json.loads(overrides)
        except ValueError:
            raise ValueError("The n overrides must be JSON like {\"82\": 0.05, \"23\": 0.12}")
    for k, v in (overrides or {}).items():
        lut[int(k)] = float(v)
    lut["default"] = float(default)
    return lut


def nlcd_to_manning(codes, lut=None, counts=None):
    """Array of NLCD class codes -> array of n (NaN codes and unknown classes
    get the default). When `counts` is a dict it is filled with the coverage of this
    read (total_cells, default_cells = cells that took the default n because no class
    matched, nodata_cells, default_n); the returned n values are unchanged either way
    (H9: reporting only)."""
    import numpy as np
    lut = lut or manning_lut()
    a = np.asarray(codes, dtype=float)
    default_n = float(lut.get("default", 0.05))
    out = np.full(a.shape, default_n)
    ok = np.isfinite(a)
    ai = np.where(ok, a, -1).astype(int)
    covered = np.zeros(a.shape, dtype=bool)
    for code, n in lut.items():
        if code == "default":
            continue
        m = ok & (ai == int(code))
        out[m] = float(n)
        covered |= m
    if counts is not None:
        counts["total_cells"] = int(a.size)
        counts["default_cells"] = int((~covered).sum())
        counts["nodata_cells"] = int((~ok).sum())
        counts["default_n"] = default_n
    return out


def lut_table(lut=None):
    lut = lut or manning_lut()
    return [(k, NLCD_NAMES.get(k, "class {}".format(k)), v) for k, v in sorted(
        (k, v) for k, v in lut.items() if k != "default")]


# --------------------------------------------------------------------------------------
# dam-inventory field names
# --------------------------------------------------------------------------------------
# Normalised (lower case, letters and digits only) names to look for, most likely first. The
# North Dakota State Water Commission inventory and the National Inventory of Dams
# both use variants of these; the match is by name, so check what it picked.
FIELD_SYNONYMS = {
    "F_ID": ["nationalid", "nidid", "nid_id", "damid", "dam_id", "ndid", "structureid", "id", "damnumber",
             "damno", "swcid", "nidfedid"],
    "F_NAME": ["damname", "name", "dam_name", "structurename"],
    "F_HEIGHT": ["maxdamheight", "damheight", "nidheight", "height", "structuralheight", "hydraulicheight",
                 "damheightft", "heightft", "hgt"],
    "F_STORAGE": ["maxpoolvol", "maxpoolvolume", "maxstorage", "nidstorage", "storage", "maxstorageacft", "storageacft",
                  "topofdamstorage", "maximumstorage", "storagetop", "normalstorage", "normalpoolvol"],
    "F_TOP": ["topofdam", "topofdamelevation", "topofdamelev", "damcrest", "crestelevation",
              "crestelev", "crestelev", "topdam", "topelev"],
    # 3.190.0: the area at the top of dam: the DWR's max_pool_area (max_pool_a in a shapefile)
    # first, and never a normal-pool area (NORMAL_AREA_RE), which stood first here before
    "F_AREA": ["maxpoolarea", "maxpoola", "maxsurfacearea", "surfacearea", "surfaceareaac",
               "surfaceareaacres", "reservoirarea", "area", "surfarea"],
    "F_PMF": ["pmfelevation", "pmfelev", "pmfwse", "pmfmaxelevation", "maxpmfelev",
              "pmflevel"],
    "F_BOTTOM": ["breachbottom", "breachbottomelevation", "breachbottomelev", "bottomelev",
                 "streambedelevation", "invertelevation"],
    "F_CREST": ["crestwidth", "topwidth", "damwidth", "crestwidthft"],
    "F_US": ["upstreamslope", "usslope", "upslope", "upstreamslopeh"],
    "F_DS": ["downstreamslope", "dsslope", "downslope", "downstreamslopeh"],
    "F_LENGTH": ["damlength", "crestlength", "length", "damlengthft", "embankmentlength"],
    # 3.12.0: the vertical datum of the elevations (text; a horizontal datum column is not one)
    "F_DATUM": ["verticaldatum", "vertdatum", "elevdatum", "elevationdatum", "elevdatm",
                "vdatum", "verticaldatm"],
}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


# a surface area at the normal pool: normal_area, normal_are (shapefile), NORMAL_POOL_AREA, ...
NORMAL_AREA_RE = re.compile(r"norm.*are")


def normal_area_note(field_names, mapping):
    """3.190.0: the log line when a layer has a normal-pool area and no area at the top of dam
    ('' otherwise). The reservoir curve joins F_AREA to the storage at the top of dam, so a
    normal-pool area there makes the storage too flat and the breach peak too low."""
    normal = [str(n) for n in field_names if NORMAL_AREA_RE.search(_norm(n))]
    if mapping.get("F_AREA") or not normal:
        return ""
    return ("F_AREA left blank: '{}' is the area at the normal pool, not at the top of dam (it "
            "can make the breach peak too low). The Runner's default reservoir shape is used; "
            "give a top of dam area for a better one.".format(normal[0]))


def suggest_fields(field_names):
    """Map F_* keys to the layer's field names by name. Returns
    ({key: field name}, [how each was found]); keys with no match are absent."""
    names = list(field_names)
    norm = {_norm(n): n for n in names}
    taken, out, how = set(), {}, []
    normal_area = {n for k, n in norm.items() if NORMAL_AREA_RE.search(k)}
    for key, syns in FIELD_SYNONYMS.items():
        hit = None
        if key == "F_AREA":
            taken |= normal_area
        for s in syns:
            n = norm.get(_norm(s))
            if n is not None and n not in taken:
                hit, why = n, "exact name"
                break
        if hit is None:
            # a field name that contains the synonym (e.g. 'DAM_HEIGHT_FT'), keys most specific first
            for s in syns:
                ns = _norm(s)
                if len(ns) < 5:
                    continue
                cand = [n for k, n in norm.items() if ns in k and n not in taken]
                if cand:
                    hit, why = sorted(cand, key=len)[0], "contains '{}'".format(s)
                    break
        if hit is not None:
            taken.add(hit)
            out[key] = hit
            how.append("{} -> {} ({})".format(key, hit, why))
    note = normal_area_note(names, out)
    return out, how + ([note] if note else [])


# --------------------------------------------------------------------------------------
# per-dam input folder
# --------------------------------------------------------------------------------------
INPUT_FILES = {
    "pmf_inflow": ("pmf_inflow.csv", "PMF inflow hydrograph (time hr, discharge cfs)"),
    "spillway": ("spillway_rating.csv", "spillway rating (elevation ft, discharge cfs)"),
    "baseline": ("baseline_outflow.csv", "your no-breach outflow (own-hydrograph method)"),
    "breach": ("breach_hydrograph.csv", "your breach hydrograph (own-hydrograph method)"),
}
INPUT_SUBFOLDER = "inputs"


def dam_input_files(dam_folder):
    """{key: path} for the files present in <dam folder>/inputs/."""
    found = {}
    for key, (fn, _d) in INPUT_FILES.items():
        for base in (os.path.join(dam_folder, INPUT_SUBFOLDER), dam_folder):
            p = os.path.join(base, fn)
            if os.path.isfile(p):
                found[key] = p
                break
    return found


# --------------------------------------------------------------------------------------
# where the models are installed
# --------------------------------------------------------------------------------------
def _home_paths(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def lisflood_candidates():
    """Places a LISFLOOD-FP build usually ends up, existing files only."""
    c = []
    env = os.environ.get("NDBREACH_LISFLOOD")
    if env:
        c.append(env)
    # 3.20.15 (install test 2026-11-18): the build the dam-suite install-all package puts in
    # <DAMSUITE_PREFIX or ~/dam-suite>/bin (lisflood, lisflood.exe on Windows). 3.24.2: before
    # PATH too, so an older LISFLOOD-FP on PATH (an 8.2 wrapper on the test box) does not win
    # over the installer's 8.3. Order: NDBREACH_LISFLOOD > installer bin > PATH > install places.
    for root in (os.environ.get("DAMSUITE_PREFIX", "").strip(), _home_paths("dam-suite")):
        if root:
            c += [os.path.join(root, "bin", "lisflood"), os.path.join(root, "bin", "lisflood.exe")]
    w = shutil.which("lisflood")
    if w:
        c.append(w)
    pats = [
        _home_paths("lisflood-fp", "lisflood"),
        _home_paths("lisflood-fp*", "build", "lisflood"),
        _home_paths("lisflood*", "build", "lisflood"),
        _home_paths("src", "lisflood*", "build", "lisflood"),
        _home_paths("Documents", "lisflood*", "build", "lisflood"),
        _home_paths("Applications", "lisflood*", "lisflood"),
        _home_paths(".ndbreach", "bin", "lisflood"),
        _home_paths("Library", "Application Support", "ndbreach", "lisflood"),
        "/opt/lisflood*/build/lisflood", "/opt/lisflood*/lisflood",
        "/usr/local/bin/lisflood", "/opt/homebrew/bin/lisflood",
    ]
    for p in pats:
        c += sorted(glob.glob(p))
    # 3.16.11 (2026-11-07, release workflow): the LISFLOOD-FP the release zip carries in
    # bin/<platform>/ comes after every installed build, so a build of the user's own wins. A
    # checkout has no bin/ (None). Never the built-in engine: that stays an explicit choice (M5).
    try:
        from .lisflood import bundled_exe
        bundled = bundled_exe()
    except Exception:                                            # noqa: BLE001
        bundled = None
    if bundled:
        c.append(bundled)
    seen, out = set(), []
    for p in c:
        if p and p not in seen and os.path.isfile(p) and os.access(p, os.X_OK):
            seen.add(p)
            out.append(p)
    return out


CONDA_ROOT_NAMES = ("miniforge3", "mambaforge", "miniconda3", "anaconda3", "micromamba",
                    ".conda")


def env_python_rel(nt=None):
    """The interpreter inside a conda env: python.exe at the env root on Windows,
    bin/python elsewhere (3.10.50: Windows envs were never found before)."""
    nt = (os.name == "nt") if nt is None else nt
    return ("python.exe",) if nt else ("bin", "python")


def anuga_python_candidates(nt=None, environ=None):
    """Python interpreters of conda environments that look like ANUGA's. `nt` / `environ`
    (default: this OS and os.environ) let the tests simulate a Windows layout."""
    nt = (os.name == "nt") if nt is None else nt
    environ = os.environ if environ is None else environ
    rel = env_python_rel(nt)
    c = []
    env = environ.get("NDBREACH_ANUGA_PYTHON")
    if env:
        c.append(env)
    roots = [_home_paths(d) for d in CONDA_ROOT_NAMES]
    if nt:      # 3.10.50: the usual Windows install places (miniforge "just me" / per user)
        for var in ("USERPROFILE", "LOCALAPPDATA"):
            base = environ.get(var)
            if base:
                roots.append(os.path.join(base, "miniforge3"))
    roots += ["/opt/homebrew/Caskroom/miniforge/base", "/opt/homebrew/Caskroom/miniconda/base",
              "/opt/miniconda3", "/opt/anaconda3", "/usr/local/miniconda3", "/opt/conda"]
    roots += [environ.get("CONDA_PREFIX", "")]
    root_prefix = environ.get("MAMBA_ROOT_PREFIX")
    if root_prefix:
        roots.append(root_prefix)
    for r in roots:
        if not r:
            continue
        for p in sorted(glob.glob(os.path.join(r, "envs", "*anuga*", *rel))):
            c.append(p)
        if "anuga" in os.path.basename(os.path.normpath(r)).lower():   # CONDA_PREFIX of an env
            c.append(os.path.join(r, *rel))
    seen, out = set(), []
    for p in c:
        if not p or not os.path.isfile(p):
            continue
        real = os.path.realpath(p)
        if real not in seen:
            seen.add(real)
            out.append(real)
    return out


def conda_env_pythons(timeout=6.0):
    """Interpreters of every conda env, when `conda` is on the PATH (slow, so
    only used when the fixed places above found nothing)."""
    exe = shutil.which("conda") or shutil.which("mamba") or shutil.which("micromamba")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "env", "list", "--json"], capture_output=True, text=True,
                           timeout=timeout, errors="replace", **NO_WINDOW)
        envs = json.loads(r.stdout).get("envs", [])
    except Exception:
        return []
    out = []
    for e in envs:
        p = os.path.join(e, *env_python_rel())
        if os.path.isfile(p) and "anuga" in os.path.basename(e).lower():
            out.append(p)
    return out


def detect_lisflood(check=None):
    """First candidate that passes `check(path) -> bool` (all pass when None)."""
    for p in lisflood_candidates():
        try:
            if check is None or check(p):
                return p
        except Exception:
            continue
    return ""


def detect_anuga_python(check=None):
    for p in anuga_python_candidates() + conda_env_pythons():
        try:
            if check is None or check(p):
                return p
        except Exception:
            continue
    return ""
