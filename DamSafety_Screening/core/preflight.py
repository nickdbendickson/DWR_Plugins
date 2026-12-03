"""Preflight check (0.13.0): the things that make a run fail halfway, checked in a few seconds
before "Run all" - and the same list as a Processing tool (17) for headless runs.

Pure Python. Everything that needs QGIS or the network goes through an `Env` the caller gives:
    env.layer_info(ref)   -> {"fields": [...], "count": n, "crs": "EPSG:...", "geometry": "point"|...}
                             or None when the layer cannot be opened (ref: a path, 'path|layername=',
                             or a QGIS layer id)
    env.values(ref, field) -> the distinct values of a field (for the dam-line join), or None
    env.url_ok(url)       -> (True, detail) / (False, why)
    env.plugin_version(key) -> the installed version of a suite plugin, or None
    env.disk_free(path)   -> free bytes, or None
    env.cpu_count()       -> int
The default Env reads GeoPackages with sqlite3 and the network with urllib; the popup and the
tool give one backed by QGIS.

A check is a dict: status ("ok" / "warn" / "fail" / "skip"), title, detail, fix. `summary` turns
the list into one line; the run should not start on a "fail".
"""
import os
import re
import shutil
import sqlite3
import tempfile
import time

from . import workflow as wf
from . import settings_groups as SG

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
THREEDEP_URL = ("https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer?f=json")
MB = 1024.0 ** 2


def _ident(name):
    """A GeoPackage table or field name safe to quote into SQL."""
    text = str(name or "")
    if not text or any(c in '"\';\n\r\x00' for c in text):
        raise sqlite3.Error("unsafe identifier")
    return text
GB = 1024.0 ** 3
# a rough need per dam for terrain clips, simulations and reports (screening cell sizes)
PER_DAM_MB = 40.0
MIN_FREE_GB = 2.0
DWR_EXPECTED = ("structure_", "dam_name", "max_dam_he", "normal_vol", "max_pool_v", "hazard_cla", "status")
STRUCT_FIELDS = (("occ_cls", "OCC_CLS", "occtype", "OCC_TYPE"),
                 ("prim_occ", "PRIM_OCC", "bldgtype", "fd_id"))
LISFLOOD_ENGINES = (0, 1)
GPU_ENGINE = 4                      # 0.21.0: tool 7's "GPU engine" (runner.ENGINES[4])


def check(status, title, detail="", fix=""):
    return {"status": status, "title": title, "detail": detail, "fix": fix}


def _shp_info(path):
    """Fields and geometry of a shapefile. Setup's folder scan accepts one; sqlite cannot open it.

    The .shp header holds the shape type at byte 32. The .dbf header holds the field names and
    the record count. No GDAL. A file that is not a shapefile returns None.
    """
    if not str(path).lower().endswith(".shp"):
        return None
    try:
        with open(path, "rb") as handle:
            head = handle.read(100)
    except OSError:
        return None
    if len(head) < 36 or int.from_bytes(head[0:4], "big") != 9994:
        return None
    shape = int.from_bytes(head[32:36], "little")
    kind = {1: "point", 8: "point", 11: "point", 18: "point", 21: "point", 28: "point",
            3: "line", 13: "line", 23: "line",
            5: "polygon", 15: "polygon", 25: "polygon"}.get(shape, "")
    fields, count, crs = [], 0, ""
    stem, _ext = os.path.splitext(path)
    dbf = stem + ".dbf"
    if not os.path.isfile(dbf):
        alt = stem + ".DBF"
        dbf = alt if os.path.isfile(alt) else ""
    if dbf:
        try:
            with open(dbf, "rb") as handle:
                hdr = handle.read(32)
                if len(hdr) >= 12:
                    count = int.from_bytes(hdr[4:8], "little")
                    header_len = int.from_bytes(hdr[8:10], "little")
                    while handle.tell() < header_len - 1:
                        desc = handle.read(32)
                        if len(desc) < 32 or desc[0] == 0x0D:
                            break
                        name = desc[:11].split(b"\x00", 1)[0].decode("latin1", "replace").strip()
                        if name:
                            fields.append(name)
        except OSError:
            fields, count = [], 0
    prj = stem + ".prj"
    if not os.path.isfile(prj):
        alt = stem + ".PRJ"
        prj = alt if os.path.isfile(alt) else ""
    if prj:
        try:
            text = open(prj, encoding="latin1", errors="replace").read()
            found = re.search(r'AUTHORITY\s*\[\s*"EPSG"\s*,\s*"(\d+)"\s*\]', text, re.I)
            if found:
                crs = "EPSG:" + found.group(1)
        except OSError:
            pass
    return {"fields": fields, "count": int(count), "crs": crs, "geometry": kind,
            "name": os.path.splitext(os.path.basename(path))[0]}


# ---------------------------------------------------------------- default env --
class Env(object):
    """Pure-Python environment: GeoPackage files, urllib, shutil."""

    timeout = 6.0

    def layer_info(self, ref):
        path, _, opts = str(ref or "").partition("|")
        if not path or not os.path.isfile(path):
            return None
        lname = opts.split("layername=", 1)[1].split("|")[0] if "layername=" in opts else None
        try:
            con = sqlite3.connect(path)
            try:
                if lname is None:
                    row = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'").fetchone()
                    if row is None:
                        return None
                    lname = row[0]
                lname = _ident(lname)
                g = con.execute("SELECT column_name, geometry_type_name, srs_id FROM gpkg_geometry_columns "
                                "WHERE table_name=?", (lname,)).fetchone()
                gcol, gtype, srs = (g[0], g[1], g[2]) if g else (None, "", None)
                cols = [r[1] for r in con.execute('PRAGMA table_info("{}")'.format(_ident(lname)))]
                n = con.execute('SELECT COUNT(*) FROM "{}"'.format(_ident(lname))).fetchone()[0]
                crs = ""
                if srs is not None:
                    r = con.execute("SELECT organization, organization_coordsys_id FROM gpkg_spatial_ref_sys "
                                    "WHERE srs_id=?", (srs,)).fetchone()
                    if r:
                        crs = "{}:{}".format(r[0], r[1])
            finally:
                con.close()
        except sqlite3.Error:
            return _shp_info(path)
        kind = {"POINT": "point", "MULTIPOINT": "point", "LINESTRING": "line", "MULTILINESTRING": "line",
                "POLYGON": "polygon", "MULTIPOLYGON": "polygon"}.get((gtype or "").upper(), "")
        return {"fields": [c for c in cols if c not in ("fid", gcol)], "count": int(n), "crs": crs,
                "geometry": kind, "name": lname}

    def values(self, ref, field):
        path, _, opts = str(ref or "").partition("|")
        if not path or not os.path.isfile(path):
            return None
        lname = opts.split("layername=", 1)[1].split("|")[0] if "layername=" in opts else None
        try:
            con = sqlite3.connect(path)
            try:
                if lname is None:
                    lname = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'").fetchone()[0]
                lname = _ident(lname)
                field = _ident(field)
                rows = con.execute('SELECT DISTINCT "{}" FROM "{}"'.format(field, lname)).fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            return None
        return {str(r[0]).strip() for r in rows if r[0] is not None}

    def rows(self, ref, fields):
        """[(value, ...)] of the given fields of a GeoPackage layer (missing fields read as None)."""
        path, _, opts = str(ref or "").partition("|")
        if not path or not os.path.isfile(path):
            return None
        lname = opts.split("layername=", 1)[1].split("|")[0] if "layername=" in opts else None
        try:
            con = sqlite3.connect(path)
            try:
                if lname is None:
                    lname = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'").fetchone()[0]
                lname = _ident(lname)
                have = {r[1] for r in con.execute('PRAGMA table_info("{}")'.format(lname))}
                sel = ", ".join('"{}"'.format(_ident(f)) if f in have else "NULL" for f in fields)
                return [tuple(r) for r in con.execute('SELECT {} FROM "{}" ORDER BY fid'.format(sel, lname))]
            finally:
                con.close()
        except sqlite3.Error:
            return None

    #: 0.66.0 (installer test 2026-11-30): seconds each try waits for an answer. One 6 s timeout on a connection
    #: that came and went stopped the whole run; the service is now asked up to three times, the later tries
    #: waiting longer, with a short pause between them. An HTTP 4xx answer is final.
    timeouts = (6.0, 12.0, 20.0)
    retry_waits = (2.0, 5.0)

    def _sleep(self, secs):
        time.sleep(secs)

    def url_ok(self, url):
        import urllib.request
        import urllib.error
        timeouts = tuple(self.timeouts) or (self.timeout,)
        detail = ""
        for n, timeout in enumerate(timeouts):
            t0 = time.time()
            again = " (try {} of {})".format(n + 1, len(timeouts)) if n else ""
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "nd-dam-screening-preflight"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    code = getattr(r, "status", 200)
                if code < 500:
                    return (code < 400), "answered in {:.1f} s (HTTP {}){}".format(time.time() - t0, code, again)
                detail = "HTTP {}".format(code)
            except urllib.error.HTTPError as e:
                detail = "HTTP {}".format(e.code)
                e.close()            # 0.76.0: the error holds the open connection (a ResourceWarning: unclosed SSLSocket)
                if e.code < 500 and e.code not in (408, 429):
                    return False, detail
            except Exception as e:                               # noqa - URLError, socket timeout
                detail = "{}".format(getattr(e, "reason", None) or e)
            if n + 1 < len(timeouts):
                self._sleep(self.retry_waits[min(n, len(self.retry_waits) - 1)] if self.retry_waits else 0)
        return False, "{} ({} tries)".format(detail, len(timeouts)) if len(timeouts) > 1 else detail

    def plugin_version(self, key):
        try:
            from ..damsuite import versions as vs
            return vs.installed(key)
        except Exception:                                        # noqa
            return None

    def disk_free(self, path):
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def cpu_count(self):
        return os.cpu_count() or 1


# ------------------------------------------------------------------- checks --
def _writable(folder):
    try:
        os.makedirs(folder, exist_ok=True)
        fd, p = tempfile.mkstemp(prefix="_preflight", dir=folder)
        os.close(fd)
        os.remove(p)
        return True, ""
    except OSError as e:
        return False, str(e)


_VRT_NOT_A_FILE = re.compile(r"^(/vsi|[A-Za-z][A-Za-z0-9_+.-]+:)")    # /vsicurl/..., https://..., NETCDF:"f.nc":v


def _vrt_sources(path, depth=0):
    """The local files a .vrt names as its sources (SourceFilename), read from its XML; a source that is itself a
    .vrt is followed (3 levels). Remote and virtual sources (/vsi..., a URL, DRIVER:...) are not files to look for.
    Anything unreadable gives an empty list: this only ever adds to what GDAL itself reports."""
    out = []
    try:
        import xml.etree.ElementTree as ET
        root = ET.parse(path).getroot()
    except Exception:                                            # noqa
        return out
    base = os.path.dirname(os.path.abspath(path))
    for el in root.iter("SourceFilename"):
        name = (el.text or "").strip()
        if not name or _VRT_NOT_A_FILE.match(name):
            continue
        f = name
        if el.get("relativeToVRT") == "1" and not os.path.isabs(name):
            f = os.path.join(base, name)
        f = os.path.normpath(f)
        out.append(f)
        if f.lower().endswith(".vrt") and depth < 3 and os.path.isfile(f):
            out.extend(_vrt_sources(f, depth + 1))
    return out


def _dem_reachable(path):
    """(ok, detail): open the DEM with GDAL and, for a VRT, confirm its source tiles exist. 0.68.0 (installer test
    2026-12-01, iMac): a .vrt whose tiles were on an unmounted drive still existed as a file, so counting files said
    'OK' while every pixel read as NoData and the screening then failed deep in the chain."""
    try:
        from osgeo import gdal
    except Exception:                                            # noqa
        return True, "(GDAL not available to open the DEM here)"
    try:
        ds = gdal.Open(path)
    except Exception as e:                                       # noqa
        return False, "GDAL could not open {} ({})".format(os.path.basename(path), e)
    if ds is None:
        return False, "GDAL could not open {}".format(os.path.basename(path))
    missing = []
    try:
        for f in (ds.GetFileList() or [])[1:]:                   # a VRT lists its source tiles here
            if not os.path.exists(f):
                missing.append(f)
    except Exception:                                            # noqa
        pass
    # GDAL up to 3.4 (the QGIS 3.34 LTR builds) leaves a source that is not on disk OUT of GetFileList(), which is
    # the very case to catch, so the .vrt's own list of sources is read as well.
    is_vrt = str(path).lower().endswith(".vrt")
    try:
        is_vrt = is_vrt or ds.GetDriver().ShortName == "VRT"
    except Exception:                                            # noqa
        pass
    if is_vrt:
        seen = {os.path.normcase(os.path.normpath(f)) for f in missing}
        for f in _vrt_sources(path):
            key = os.path.normcase(os.path.normpath(f))
            if key not in seen and not os.path.exists(f):
                seen.add(key)
                missing.append(f)
    ds = None
    if missing:
        return False, "{} of its source tiles are not on disk, e.g. {} (is the drive mounted?)".format(
            len(missing), os.path.basename(missing[0]))
    return True, ""


def dams_in_scope(env, dwr_ref, S, total):
    """0.76.0: how many DWR dams the run is about. With a county chosen, only that county's dams
    (the layer's own `county` field; a dam with no county is counted), so the disk estimate for
    Cass is not the estimate for the whole state. `total` when there is no county, no such field,
    or the layer cannot be read."""
    county = str((S or {}).get("inventory_county") or "").strip().lower()
    if not county or not total:
        return total
    try:
        rows = env.rows(dwr_ref, ("county",))
    except Exception:                                            # noqa - a layer that cannot be read
        return total
    if not rows or all(r[0] is None for r in rows):
        return total
    return sum(1 for (c,) in rows if c is None or str(c).strip() == "" or str(c).strip().lower() == county)


def only_ids_count(S):
    """How many dams settings['only_ids'] names (comma separated, as tool
    1's ONLY_IDS reads them; 0 = no filter)."""
    raw = S.get("only_ids") if isinstance(S, dict) else None
    if isinstance(raw, (list, tuple)):
        raw = ",".join(str(x) for x in raw)
    ids = {x.strip().upper() for x in str(raw or "").split(",") if x.strip()}
    return len(ids)


def _slot(S, work, slot):
    try:
        ref = wf.slot_source(slot, work, S) or ""
    except Exception:                                            # noqa
        ref = (S.get(slot) or "").strip()
    if ref:
        return ref
    try:
        from ..damsuite.suite_fill import layers_for_settings
        return layers_for_settings(S).get(slot) or ""
    except Exception:                                            # noqa
        return ""


def _pack_hit(S, slot):
    """Offline-pack data set for a slot Override inputs does not have as a file."""
    try:
        from ..damsuite.suite_fill import layers_for_settings, pack_slot
    except Exception:                                            # noqa
        return None
    found = layers_for_settings(S)
    path = found.get("pack") or (S.get("package") or "")
    return pack_slot(path, slot)


def _pack_check(S):
    """0.17.45: the offline pack the Inputs read (suite folder or package) against its
    manifest.json: a check row, or None when no pack is in use. Read-only."""
    try:
        from ..damsuite.suite_fill import layers_for_settings
        from ..damsuite import packcheck as PC
        found = layers_for_settings(S)
        path = found.get("pack") or ""
        if not path or not (PC.detect_format(path) or PC.manifest_problem(path)):
            return None                  # 0.17.48: a broken manifest.json is a FAILED row
        res = PC.check_pack(path)
    except Exception as e:                                       # noqa
        return check(WARN, "Offline pack vs manifest.json", "the check could not run: {}".format(e))
    if res.ok:
        return check(OK, "Offline pack vs manifest.json", res.summary())
    bad = [i.line() for i in res.issues if i.level != PC.NOTE]
    more = " (+{} more)".format(len(bad) - 6) if len(bad) > 6 else ""
    return check(WARN, "Offline pack vs manifest.json", "{} | {}{}".format(
        res.summary(), " | ".join(bad[:6]), more),
        "The layers named are missing or not what the manifest says: rebuild or update the "
        "offline pack, or pick those layers under Override inputs on the Run tab.")


def run_checks(work, settings, steps=None, env=None, n_dams=None):
    """The preflight list for a work folder, the window's settings and the steps that would run
    (default: the chain plan). Never raises; a check that cannot be made says so."""
    env = env or Env()
    S = wf.default_settings()
    S.update(settings or {})
    out = []
    if steps is None:
        try:
            include = tuple(k for k in wf.CHAIN_OPTIONAL if k in (S.get("chain") or []))
            steps = wf.chain_plan(work, S, include) if work and os.path.isdir(work) else list(wf.KEYS)
        except Exception:                                        # noqa
            steps = list(wf.KEYS)
    steps = list(steps or [])
    plan = ", ".join(SG.plain(k, wf.TITLE.get(k)) for k in steps) or "nothing"

    # -- work folder
    if not work:
        out.append(check(FAIL, "Work folder", "none chosen", "Choose or create a work folder."))
    else:
        ok, why = _writable(work)
        out.append(check(OK if ok else FAIL, "Work folder", work if ok else "{}: {}".format(work, why),
                         "" if ok else "Choose a folder you can write to."))
        free = env.disk_free(work) if ok else None
        if free is not None:
            need_dams = n_dams
            if need_dams is None:
                dwr_ref = _slot(S, work, "dwr")
                info = env.layer_info(dwr_ref) if "1" in steps else None
                need_dams = info["count"] if info else None
                need_dams = dams_in_scope(env, dwr_ref, S, need_dams)
                only = only_ids_count(S)
                if only and "1" in steps:
                    # 0.18.1: a one-dam (only_ids) run needs room for those dams, not the layer
                    need_dams = min(only, need_dams) if need_dams else only
            need_gb = (need_dams or 0) * PER_DAM_MB / 1024.0
            detail = "{:.1f} GB free".format(free / GB)
            if need_dams:
                detail += "; roughly {:.1f} GB for {} dams at screening cell sizes".format(need_gb, need_dams)
            status = OK
            if free / GB < MIN_FREE_GB or (need_dams and free / GB < need_gb):
                status = WARN
            out.append(check(status, "Disk space", detail, "" if status == OK else
                             "Free space on this drive or use a smaller cell size / corridor."))
    out.append(check(OK, "Steps that would run", plan, ""))

    # -- terrain
    needs_terrain = any(k in steps for k in ("2", "16")) or ("7" in steps and int(S.get("larger_clips") or 0) > 0)
    if needs_terrain:
        local = int(S.get("terrain_source") or 0) == 1 or ("7" in steps and int(S.get("larger_clips") or 0) == 2
                                                           and not any(k in steps for k in ("2", "16")))
        if local:
            ref = (S.get("local_dem") or "").strip()
            tiles = []
            dem_path = None
            if ref and os.path.isfile(ref):
                dem_path, tiles = ref, [ref]        # local_dem set straight to a DEM or a .vrt
            elif ref and os.path.isdir(ref):
                try:
                    from . import terrain
                    tiles = terrain.list_local_tiles(ref)
                except Exception:                                # noqa
                    tiles = [os.path.join(ref, f) for f in os.listdir(ref)
                             if f.lower().endswith((".tif", ".tiff", ".img", ".vrt"))]
                if tiles:
                    dem_path = next((t for t in tiles if t.lower().endswith(".vrt")), tiles[0])
            if dem_path:
                reachable, why = _dem_reachable(dem_path)
                if reachable:
                    out.append(check(OK, "Local LiDAR DEM", "{} tile(s) in {}".format(len(tiles), ref)))
                else:
                    out.append(check(FAIL, "Local LiDAR DEM", why,
                                     "Mount the drive that holds the DEM, or point 'Local DEM folder' at a reachable "
                                     "folder of .tif / .img tiles, or use 3DEP."))
            else:
                out.append(check(FAIL, "Local LiDAR DEM", "no DEM tiles in {}".format(ref or "(no folder)"),
                                 "Point 'Local DEM folder' at the folder of .tif / .img tiles, or use 3DEP."))
        else:
            ok, detail = env.url_ok(THREEDEP_URL)
            out.append(check(OK if ok else FAIL, "USGS 3DEP service", detail,
                             "" if ok else "No internet to the USGS service: connect, or switch the terrain "
                             "source to a local DEM folder."))
    else:
        out.append(check(SKIP, "Terrain source", "no step that fetches terrain is planned"))

    # -- engine
    if any(k in steps for k in ("7", "9")):
        eng = int(S.get("engine") or 0)
        if eng in LISFLOOD_ENGINES:
            exe = (S.get("exe") or "").strip()
            # The same search the flood uses (parameter, NDBREACH_LISFLOOD, then PATH). A check
            # that only looked at the box used to fail a run that would have found the program.
            from ..algorithms.run_breach_sim import _find_lisflood
            found = _find_lisflood(exe, lambda _m: None)
            if found and os.path.isfile(found):
                out.append(check(OK, "LISFLOOD-FP", found))
            else:
                out.append(check(FAIL, "LISFLOOD-FP", "executable not found: {}".format(exe or "(none)"),
                                 "Give the LISFLOOD-FP executable (the flood looks in that box, then "
                                 "NDBREACH_LISFLOOD, then PATH), or choose the built-in engine."))
        elif eng == GPU_ENGINE:
            try:
                from . import metalflood as _mf
                ok, why = _mf.available()
            except Exception as e:                               # noqa - a check result
                ok, why = False, str(e)
            out.append(check(OK if ok else FAIL, "Flood engine", "Boann (GPU engine): " + why,
                             "" if ok else "Choose LISFLOOD-FP or a built-in engine, or install a "
                             "C++ compiler (Xcode command line tools on a Mac)."))
        else:
            out.append(check(OK, "Flood engine", "built-in engine (no install needed)"))
        workers = int(S.get("workers") or 0)
        cpus = env.cpu_count()
        if workers > cpus:
            out.append(check(WARN, "Dams at the same time", "{} asked, {} CPU(s) here".format(workers, cpus),
                             "Lower it to the CPU count or less."))

    # -- layers
    def layer(slot, label, needed, geometry=None, fields=(), any_of=()):
        ref = _slot(S, work, slot)
        if not needed:
            return None
        if not ref:
            packed = _pack_hit(S, slot)
            if packed:
                out.append(check(OK, label, "offline pack: {:,} feature(s) ({})".format(
                    packed["count"], packed["name"])))
                return {"fields": [], "count": packed["count"], "crs": "EPSG:4326",
                        "geometry": (packed.get("geometry") or "").split(",")[0].lower(),
                        "name": packed["name"], "source": "offline pack"}
            if slot == "waterbodies":
                fix = ("Download offline layers for this county, or build the data package (step 0). "
                       "Or pick a polygon layer under Override inputs on the Run tab.")
            elif slot in ("dwr", "dam_lines"):
                # 0.74.0: Download offline layers writes DWR dams and dam lines from the
                # DWR MapService. The data package (step 0) still does too.
                fix = ("Download offline layers for this county. That download includes "
                       "DWR dams and dam lines from the DWR MapService. Or build the data "
                       "package (step 0). Or pick the layer under Override inputs on the Run tab.")
            else:
                fix = ("Download offline layers for this county, or build the data package (step 0). "
                       "Or pick it under Override inputs on the Run tab.")
            out.append(check(FAIL if slot in ("dwr", "dam_lines", "waterbodies") else WARN, label,
                             "NHD waterbodies are not in the suite folder or the offline pack"
                             if slot == "waterbodies" else
                             "no layer chosen (and none in the suite folder or the offline pack)",
                             fix))
            return None
        info = env.layer_info(ref)
        if info is None:
            out.append(check(WARN, label, "{} - the preflight could not open it here".format(ref),
                             "Check the layer opens in QGIS; a project layer is fine, the check reads files."))
            return None
        problems = []
        if geometry and info.get("geometry") and info["geometry"] != geometry:
            problems.append("geometry is {} (needs {})".format(info["geometry"], geometry))
        missing = [f for f in fields if f not in info["fields"]]
        if missing:
            problems.append("fields not found: {}".format(", ".join(missing)))
        if any_of and not any(any(a in info["fields"] for a in alts) for alts in any_of):
            problems.append("none of the fields {} found".format(" / ".join("|".join(a) for a in any_of)))
        if not info.get("crs"):
            problems.append("no CRS recorded")
        detail = "{} feature(s), {}".format(info["count"], info.get("crs") or "CRS unknown")
        if info["count"] == 0:
            problems.append("empty layer")
        if problems:
            out.append(check(WARN if info["count"] else FAIL, label, detail + "; " + "; ".join(problems),
                             "Pick the field names in the tool's dialog if they differ, or fix the layer."))
        else:
            out.append(check(OK, label, detail))
        return info

    dwr = layer("dwr", "ND DWR dams", "1" in steps, "point", fields=(), any_of=(("structure_", "structure_id"),))
    if dwr is not None and dwr.get("source") != "offline pack":
        names = {str(f).lower() for f in (dwr.get("fields") or [])}
        # MapService SpatiaLite keeps the full names. The truncated 'Dams by Hazard Class'
        # export does not. A pack layer has no field list here. Neither is a warning.
        mapservice = {"structure_id", "dam_name", "hazard_class", "max_dam_height"} <= names
        missing = [f for f in DWR_EXPECTED if f.lower() not in names]
        if missing and not mapservice:
            out.append(check(WARN, "DWR export fields", "not the standard 'Dams by Hazard Class' names: {} missing".format(
                ", ".join(missing)), "Tool 1's field pickers can take other names."))
    layer("waterbodies", "Water bodies", any(k in steps for k in ("3", "16")), "polygon")
    lines = layer("dam_lines", "DWR dam lines", "4" in steps, "line", any_of=(("structure_id", "structure_"),))
    if dwr is not None and lines is not None:
        ids = env.values(_slot(S, work, "dwr"), "structure_" if "structure_" in dwr["fields"] else "structure_id")
        lids = env.values(_slot(S, work, "dam_lines"), "structure_id" if "structure_id" in lines["fields"] else "structure_")
        if ids is not None and lids is not None:
            without = len(ids - lids)
            if without:
                out.append(check(WARN, "Dams without a dam line", "{} of {} dams have no DWR dam line".format(
                    without, len(ids)), "Their breach direction falls back to 'away from the reservoir centroid' "
                    "(dir_conf = low): check them on the Review tab."))
            else:
                out.append(check(OK, "Dams without a dam line", "every dam has a dam line"))
    layer("structures", "Structures", any(k in steps for k in ("6", "8")), None, any_of=STRUCT_FIELDS)
    optional = any(k in steps for k in ("6", "7", "8", "9"))
    layer("streams", "3DHP flowlines", optional or any(k in steps for k in ("3", "7")), "line")
    layer("roads", "Roads", optional, "line")
    layer("rail", "Railroads", optional, "line")
    layer("lifelines", "Lifeline facilities", optional)
    layer("nid", "NID dams", "1" in steps, "point")
    pk = _pack_check(S)                                          # 0.17.45
    if pk is not None:
        out.append(pk)
    # -- hazard criterion / charts
    if "8" in steps or "9" in steps:
        crit = int(S.get("crit") or 0)
        chart = (S.get("chart_file") or "").strip()
        if crit == 0:
            try:
                from . import hazard as hz
                hz.load_ready_charts(chart or None)
                out.append(check(OK, "ACER TM 11 charts", chart or "the plugin's chart file"))
            except Exception as e:                               # noqa
                out.append(check(FAIL, "ACER TM 11 charts", str(e)[:200],
                                 "Digitize and sign off the charts in DamSafety Hazard, or choose another criterion."))
        else:
            out.append(check(OK, "Hazard criterion", "no chart file needed"))
    # -- other plugins
    if "7b" in steps:
        v = env.plugin_version("ndbreach")
        out.append(check(OK if v else FAIL, "DamSafety Runner", "version {}".format(v) if v else "not installed",
                         "" if v else "Install DamSafety Runner, or leave the detailed runs out."))
    # -- settings file
    try:
        from ..damsuite import settings as DS
        p = (S.get("settings_file") or "").strip() or DS.current_path()
        if p:
            s = DS.load_current(p)
            if s is None:
                out.append(check(WARN, "Settings file", DS.load_current.problem or p,
                                 "Fix or re-choose the file; the tools use their own defaults meanwhile."))
            else:
                n = len([k for k in s.values if k[0] == SG.PLUGIN and k[1] != DS.WINDOW])
                out.append(check(OK, "Settings file", "{} ({} value(s) set for this plugin)".format(p, n)))
        else:
            out.append(check(OK, "Settings file", "none: the tools' own starting values"))
    except Exception as e:                                       # noqa
        out.append(check(WARN, "Settings file", "could not be checked: {}".format(e)))
    return out


def summary(checks):
    """One line: 'ready', 'ready, N warning(s)' or 'not ready: <first failure>'."""
    fails = [c for c in checks if c["status"] == FAIL]
    warns = [c for c in checks if c["status"] == WARN]
    if fails:
        return "not ready: {} - {}".format(fails[0]["title"], fails[0]["detail"]) + (
            " (+{} more)".format(len(fails) - 1) if len(fails) > 1 else "")
    if warns:
        return "ready, {} warning(s)".format(len(warns))
    return "ready"


def ready(checks):
    return not any(c["status"] == FAIL for c in checks)


MARK = {OK: "OK  ", WARN: "WARN", FAIL: "FAIL", SKIP: "--  "}


def report_lines(checks):
    lines = ["Preflight: " + summary(checks), ""]
    for c in checks:
        lines.append("{} {}: {}".format(MARK.get(c["status"], c["status"]), c["title"], c["detail"]))
        if c.get("fix") and c["status"] in (WARN, FAIL):
            lines.append("       -> " + c["fix"])
    return lines
