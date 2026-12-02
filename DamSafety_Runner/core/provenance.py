"""Run manifest: what produced a set of results, so a submittal can be reproduced and checked.

`build_manifest` collects the software versions, the model executables (with SHA-256), every
input file (path, size, modification time, SHA-256), the settings, the dam data and the output
rasters (SHA-256). The manifest carries a digest of its own content. `verify_manifest`
recomputes the hashes and says which inputs or outputs changed since the run.

A file larger than `FULL_HASH_LIMIT` is hashed from its size and three 8 MB pieces (start,
middle, end) and marked "sampled": it catches edits and replacements, not every possible
change. Its size and modification time are recorded beside it, as for every file. Nothing here
needs QGIS or GDAL; their versions are recorded when importable.

3.123.0 (manifest_version 2, PierreD 2026-12-01): every input .vrt also records the files it lists
("tiles", nested .vrt followed, `vrt_sources`) so a changed tile is caught; the software block
names the Runner, DamSafety Core, PROJ, the OS, the flood engine (name, path, version) and the
git commit of a checkout; `effective` holds the settings that decided the flood (engine, cell,
Manning n, the CFL used, pool, breach); `run` holds the start and end, the wall time and how the
run ended ("ok", "failed", "cancelled"), also for a run that failed (`write_failure_manifest`).
All of it is best effort: a part that cannot be read is left out, never a failed run. A
version 1 manifest still verifies.
"""
import datetime
import hashlib
import html
import json
import os
import platform
import re
import subprocess
import sys

FULL_HASH_LIMIT = 2 * 1024 ** 3
PIECE = 8 * 1024 ** 2
MANIFEST_NAME = "run_manifest.json"
PREVIOUS_NAME = "run_manifest.previous.json"   # 3.123.0: the last manifest a failed run replaced
MANIFEST_VERSION = 2
# 3.123.0: at most this many bytes of .vrt tiles are hashed per manifest (a statewide mosaic
# can list hundreds of GB); the rest record size and modification time only ("hash_skipped")
TILE_HASH_BUDGET = 20 * 1024 ** 3
VRT_MAX_DEPTH = 4
EXE_VERSION_TIMEOUT_S = 10.0
RUN_OK, RUN_FAILED, RUN_CANCELLED = "ok", "failed", "cancelled"
_cache = {}
_exe_cache = {}
_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def file_digest(path, full_limit=FULL_HASH_LIMIT):
    """{"sha256", "size", "mtime", "sampled"} of a file, or {"missing": True}."""
    try:
        st = os.stat(path)
    except OSError:
        return {"missing": True}
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns, full_limit)
    if key in _cache:
        return dict(_cache[key])
    h = hashlib.sha256()
    sampled = st.st_size > full_limit
    try:
        with open(path, "rb") as f:
            if not sampled:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            else:
                h.update(str(st.st_size).encode())
                for pos in (0, max(0, st.st_size // 2 - PIECE // 2), max(0, st.st_size - PIECE)):
                    f.seek(pos)
                    h.update(f.read(PIECE))
    except OSError as e:
        return {"missing": True, "error": str(e)}
    out = {"sha256": h.hexdigest(), "size": st.st_size,
           "mtime": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
           "sampled": sampled}
    _cache[key] = dict(out)
    return out


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- .vrt tiles
_SRC = re.compile(r"<SourceFilename\b([^>]*)>(.*?)</SourceFilename>", re.S | re.I)
_REL = re.compile(r"relativeToVRT\s*=\s*[\"']?1", re.I)


def vrt_sources(path, _depth=0, _seen=None):
    """The files a GDAL .vrt lists (SourceFilename), in order, without repeats, as absolute
    paths; a listed .vrt is followed (VRT_MAX_DEPTH deep) and its tiles follow it. A /vsi path
    is kept as written. Read with a regular expression, so no XML entity is ever expanded.
    [] when the file cannot be read."""
    seen = set() if _seen is None else _seen
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    base = os.path.dirname(os.path.abspath(path))
    out = []
    for attrs, raw in _SRC.findall(text):
        name = html.unescape(raw.strip())
        if not name:
            continue
        if not name.startswith("/vsi") and _REL.search(attrs) and not os.path.isabs(name):
            name = os.path.normpath(os.path.join(base, name))
        key = os.path.normcase(name)
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
        if name.lower().endswith(".vrt") and _depth + 1 < VRT_MAX_DEPTH:
            out.extend(vrt_sources(name, _depth + 1, seen))
    return out


def input_record(path, budget=None):
    """One input: {"path", sha256/size/mtime/sampled (file_digest)} and, for a .vrt, "tiles"
    [{"path", ...digest}] and "tile_count". `budget` is a one-item list of the tile bytes left to
    hash (TILE_HASH_BUDGET for the whole manifest); a tile past it records size and mtime only,
    with "hash_skipped". Never raises."""
    rec = dict(path=path, **file_digest(path))
    if not str(path).lower().endswith(".vrt"):
        return rec
    budget = budget if budget is not None else [TILE_HASH_BUDGET]
    tiles = []
    try:
        for t in vrt_sources(path):
            if t.startswith("/vsi"):
                tiles.append({"path": t, "missing": True, "error": "not a local file"})
                continue
            try:
                st = os.stat(t)
            except OSError:
                tiles.append({"path": t, "missing": True})
                continue
            cost = min(st.st_size, FULL_HASH_LIMIT)
            if cost > budget[0]:
                tiles.append({"path": t, "size": st.st_size, "mtime": datetime.datetime
                              .fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                              "hash_skipped": "over the tile hash budget of {} GB".format(
                                  TILE_HASH_BUDGET // 1024 ** 3)})
                continue
            budget[0] -= cost
            tiles.append(dict(path=t, **file_digest(t)))
    except Exception as e:                                      # noqa - a record, never a stop
        rec["tiles_error"] = "{}: {}".format(type(e).__name__, e)
    rec["tiles"] = tiles
    rec["tile_count"] = len(tiles)
    return rec


# --------------------------------------------------------------------------- versions
def _metadata_version_of(folder):
    try:
        with open(os.path.join(folder, "metadata.txt"), encoding="utf-8-sig") as fh:
            for line in fh:
                if line.strip().lower().startswith("version="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return None


def core_version():
    """DamSafety Core's version (the metadata.txt beside the damsuite package this plugin
    uses), or None."""
    try:
        from .. import damsuite
        real = os.path.dirname(os.path.abspath(damsuite.__file__))
        return _metadata_version_of(os.path.dirname(real))
    except Exception:                                           # noqa
        return None


def proj_version():
    try:
        from osgeo import osr
        return "{}.{}.{}".format(osr.GetPROJVersionMajor(), osr.GetPROJVersionMinor(),
                                 osr.GetPROJVersionMicro())
    except Exception:                                           # noqa
        pass
    try:
        import pyproj
        return str(pyproj.proj_version_str)
    except Exception:                                           # noqa
        return None


def os_info():
    u = platform.uname()
    return {"system": u.system, "release": u.release, "version": u.version,
            "machine": u.machine}


def git_info(start=None):
    """{"commit", "branch"} of the git checkout holding `start` (default: this plugin), read
    from .git without running git; None outside a checkout (an installed plugin)."""
    try:
        d = os.path.abspath(start or _PLUGIN_DIR)
        for _ in range(6):
            g = os.path.join(d, ".git")
            if os.path.isfile(g):                               # a worktree: "gitdir: <path>"
                with open(g, encoding="utf-8") as f:
                    line = f.read().strip()
                if line.startswith("gitdir:"):
                    g = os.path.normpath(os.path.join(d, line[7:].strip()))
            if os.path.isdir(g):
                return _git_head(g)
            up = os.path.dirname(d)
            if up == d:
                break
            d = up
    except Exception:                                           # noqa
        pass
    return None


def _git_head(gitdir):
    with open(os.path.join(gitdir, "HEAD"), encoding="utf-8") as f:
        head = f.read().strip()
    if not head.startswith("ref:"):
        return {"commit": head, "branch": None}
    ref = head[4:].strip()
    common = gitdir
    cd = os.path.join(gitdir, "commondir")
    if os.path.isfile(cd):
        with open(cd, encoding="utf-8") as f:
            common = os.path.normpath(os.path.join(gitdir, f.read().strip()))
    for root in (gitdir, common):
        p = os.path.join(root, *ref.split("/"))
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return {"commit": f.read().strip(), "branch": ref.rsplit("refs/heads/", 1)[-1]}
    packed = os.path.join(common, "packed-refs")
    if os.path.isfile(packed):
        with open(packed, encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split(" ")
                if len(parts) == 2 and parts[1] == ref:
                    return {"commit": parts[0], "branch": ref.rsplit("refs/heads/", 1)[-1]}
    return {"commit": None, "branch": ref.rsplit("refs/heads/", 1)[-1]}


def exe_version(exe, timeout=EXE_VERSION_TIMEOUT_S, runner=None):
    """The first lines LISFLOOD-FP prints for `-version` (a program named lisflood*, nothing
    else is started), or None. Cached per file (path, size, mtime); never raises."""
    try:
        if not exe or not os.path.isfile(exe):
            return None
        if not os.path.basename(exe).lower().startswith("lisflood"):
            return None
        st = os.stat(exe)
        key = (os.path.abspath(exe), st.st_size, st.st_mtime_ns)
        if key in _exe_cache:
            return _exe_cache[key]
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        run = runner or subprocess.run
        p = run([exe, "-version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, timeout=timeout, **kw)
        out = p.stdout.decode("utf-8", "replace") if isinstance(p.stdout, bytes) else str(p.stdout or "")
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()][:3]
        v = " | ".join(lines)[:300] or None
        _exe_cache[key] = v
        return v
    except Exception:                                           # noqa - a record, never a stop
        return None


def engine_info(exe, anuga_python=""):
    """{"name", "path", "version"} of the flood engine of `exe` (Boann: its solver's engine and
    version; LISFLOOD-FP: what -version prints; the built-in engine: the Runner's version)."""
    info = {"path": exe or None}
    try:
        from . import lisflood as _lf
        info["name"] = _lf.engine_name(exe)
        b = _lf.boann_info(exe)
        if b:
            info["version"] = "{} {}".format(b.get("engine", "Boann"),
                                             b.get("engine_version") or b.get("version"))
        elif _lf.is_builtin(exe):
            info["version"] = "Runner {}".format(_metadata_version_of(_PLUGIN_DIR))
        else:
            info["version"] = exe_version(exe)
    except Exception:                                           # noqa
        pass
    if anuga_python:
        info["anuga_python"] = anuga_python
    return info


def software_versions(exe="", anuga_python=""):
    import numpy as np
    v = {"python": sys.version.split()[0], "platform": platform.platform(),
         "numpy": np.__version__}
    # 3.123.0: the suite's own versions, PROJ, the OS and a checkout's commit
    for k, f in (("runner", lambda: _metadata_version_of(_PLUGIN_DIR)), ("core", core_version),
                 ("proj", proj_version), ("os", os_info), ("git", git_info)):
        try:
            val = f()
        except Exception:                                       # noqa
            val = None
        if val is not None:
            v[k] = val
    try:
        from osgeo import gdal
        v["gdal"] = gdal.__version__
    except Exception:
        pass
    try:
        from qgis.core import Qgis
        v["qgis"] = Qgis.QGIS_VERSION
    except Exception:
        pass
    try:
        from scipy import __version__ as sv
        v["scipy"] = sv
    except Exception:
        pass
    if exe:
        v["lisflood_exe"] = dict(path=exe, **file_digest(exe))
        v["engine"] = engine_info(exe, anuga_python)
        if v["engine"].get("version") and not v["lisflood_exe"].get("missing"):
            v["lisflood_exe"]["version"] = v["engine"]["version"]
        # 3.62.0: a Boann run records Boann's own version and solver beside the Runner's version
        try:
            from . import lisflood as _lf
            boann = _lf.boann_info(exe)
        except Exception:
            boann = None
        if boann:
            v["boann"] = boann
    if anuga_python:
        v["anuga_python"] = anuga_python
    return v


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, default=str, separators=(",", ":"))


def digest_of(manifest):
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    return hashlib.sha256(_canonical(body).encode()).hexdigest()


def inputs_block(input_files):
    """{label: input_record} of {label: path}; one tile hash budget for all of them."""
    budget = [TILE_HASH_BUDGET]
    return {k: input_record(p, budget) for k, p in (input_files or {}).items() if p}


def build_manifest(tool_version, settings, dam, dam_xy, inflow_point, hydrograph_summary,
                   input_files=None, outputs=None, exe="", anuga_python="", extra=None,
                   started=None, effective=None):
    """A manifest dict. `input_files` {label: path} and `outputs` {label: path}. `effective`
    (3.123.0): the settings that decided the flood, as workflow._manifest_effective makes it."""
    m = {"manifest_version": MANIFEST_VERSION,
         "tool": tool_version,
         "created": _now(),
         "run_started": started,
         "software": software_versions(exe, anuga_python),
         "settings": settings, "dam": dam, "dam_xy": list(dam_xy) if dam_xy else None,
         "inflow_point": inflow_point, "hydrograph": hydrograph_summary,
         "inputs": inputs_block(input_files),
         "outputs": {k: dict(path=p, **file_digest(p)) for k, p in (outputs or {}).items()
                     if p and os.path.exists(p)}}
    if effective:
        m["effective"] = effective
    if extra:
        m["extra"] = extra
    m["manifest_sha256"] = digest_of(m)
    return m


def write_manifest(path, manifest):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, default=str)
    return path


def run_block(started, t0, status, error=None, finished=None, now=None):
    """{"started", "finished", "wall_time_s", "status", "error"} of a run that began at
    `started` (ISO text) / `t0` (time.time())."""
    import time
    end = time.time() if now is None else now
    return {"started": started, "finished": finished or _now(),
            "wall_time_s": round(max(0.0, end - float(t0)), 1), "status": status,
            "error": error}


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def stamp_run(path, run):
    """Put `run` (run_block) into the manifest at `path` and re-seal it. True when written;
    never raises."""
    try:
        m = _load(path)
        m["run"] = run
        m["manifest_version"] = max(int(m.get("manifest_version") or 1), MANIFEST_VERSION)
        m["manifest_sha256"] = digest_of(m)
        write_manifest(path, m)
        return True
    except Exception:                                           # noqa
        return False


def update_manifest(path, change):
    """Load the manifest at `path`, call change(m), re-seal and write it. True when written;
    never raises (the manifest is an extra)."""
    try:
        m = _load(path)
        change(m)
        m["manifest_sha256"] = digest_of(m)
        write_manifest(path, m)
        return True
    except Exception:                                           # noqa
        return False


def write_failure_manifest(path, tool_version, settings, dam, dam_xy, input_files, exe,
                           anuga_python, run, effective=None):
    """3.123.0: the manifest of a run that did not finish (run["status"] "failed" or
    "cancelled"): software, settings, inputs and how it ended; no outputs. A manifest an earlier
    run left at `path` is kept as PREVIOUS_NAME beside it. Returns the path or None; never
    raises."""
    try:
        if os.path.isfile(path):
            os.replace(path, os.path.join(os.path.dirname(path), PREVIOUS_NAME))
        m = build_manifest(tool_version, settings, dam, dam_xy, None, None, input_files, {},
                           exe, anuga_python, started=run.get("started"), effective=effective)
        m["run"] = run
        m["manifest_sha256"] = digest_of(m)
        return write_manifest(path, m)
    except Exception:                                           # noqa
        return None


def flatten_outputs(*groups):
    """{label: path} from dicts of kind->path (final, baseline, increment ...)."""
    out = {}
    for prefix, g in groups:
        for k, p in (g or {}).items():
            out["{}{}".format(prefix, k)] = p
    return out


def verify_manifest(path, folder=None):
    """Check a manifest file. Returns {"ok", "problems", "checked", "manifest"}.

    The manifest's own digest, then each input and output against its recorded hash. Paths are
    tried as recorded and, when missing, relative to `folder` (the dam folder, if it moved)."""
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    problems = []
    if digest_of(m) != m.get("manifest_sha256"):
        problems.append("the manifest itself was edited after it was written")
    run = m.get("run") or {}
    if run.get("status") not in (None, RUN_OK):
        problems.append("the run this manifest records did not finish ({}{})".format(
            run.get("status"), ": " + str(run["error"]) if run.get("error") else ""))
    checked = 0
    for label, rec in (m.get("inputs") or {}).items():
        for t in (rec.get("tiles") or []) if isinstance(rec, dict) else []:
            if t.get("missing"):
                continue
            d = file_digest(t.get("path", ""))
            checked += 1
            if d.get("missing"):
                problems.append("tile of input '{}' is missing: {}".format(label, t.get("path")))
            elif t.get("hash_skipped"):
                if d.get("size") != t.get("size") or d.get("mtime") != t.get("mtime"):
                    problems.append("tile of input '{}' changed since the run (size or date): "
                                    "{}".format(label, t.get("path")))
            elif d.get("sha256") != t.get("sha256") or d.get("size") != t.get("size"):
                problems.append("tile of input '{}' changed since the run: {}".format(
                    label, t.get("path")))
    for group in ("inputs", "outputs"):
        for label, rec in (m.get(group) or {}).items():
            p = rec.get("path", "")
            if not os.path.exists(p) and folder:
                alt = os.path.join(folder, os.path.basename(p))
                if os.path.exists(alt):
                    p = alt
            if rec.get("missing"):
                continue
            d = file_digest(p)
            checked += 1
            if d.get("missing"):
                problems.append("{} '{}' is missing: {}".format(group[:-1], label, rec.get("path")))
            elif d.get("sha256") != rec.get("sha256") or d.get("size") != rec.get("size"):
                problems.append("{} '{}' changed since the run: {}".format(
                    group[:-1], label, p))
    exe = (m.get("software") or {}).get("lisflood_exe")
    if exe and exe.get("sha256"):
        epath = exe.get("path", "")
        if not os.path.exists(epath):
            # Runner 3.101.1: Boann's engine files moved from core/metalflood to DamSafety Core
            from . import lisflood as _lf
            epath = _lf._legacy_boann(epath) or epath
        d = file_digest(epath)
        checked += 1
        if d.get("missing"):
            problems.append("the LISFLOOD-FP executable is not at {} any more".format(
                exe.get("path")))
        elif d.get("sha256") != exe["sha256"]:
            problems.append("the LISFLOOD-FP executable at {} is not the one used for the run "
                            "(different SHA-256)".format(exe.get("path")))
    return {"ok": not problems, "problems": problems, "checked": checked, "manifest": m}
