"""Crest-burn terrain prep (ND Runner 3.28.0 / DamSafety Runner 3.15.0): keep road and rail embankments in a coarse model grid.

Why
---
A model cell of 10 m or more is the AVERAGE of the 1 m lidar inside it. A section-line road
embankment is 8-15 m wide at its toe and 1-2 m high, so the averaged cell stands well below the
real crest, and on a flat plain the flood sheets over roads that a finer grid (or the real
ground) keeps it behind. DWR-2801 (Absaraka), 2026-11-05: burning the true 1 m crest into the
10 m cells crossed by a road or rail line took the extent from 1.46x to 1.33x of the DSS-WISE
reference at > 0.5 ft (LISFLOOD 5 m: 1.14x) with the cell size unchanged; aligning a mesh to the
same lines WITHOUT the burn changed nothing. The lever is whether the crest survives in the
terrain, not the mesh or the solver.

What it does
------------
`CrestBurnTerrain` wraps the run's terrain source. For every model read at a cell of
MIN_CELL_M or more, each cell that a road or rail line crosses is raised to the HIGHEST
elevation of a fine (1 m) DEM inside that cell. It never lowers a cell, and leaves alone:

  * cells near a known bridge (an inventory crossing of kind "bridge"; the deck is not in a
    bare-earth DEM, so the cell's maximum is the abutment and would close the opening);
  * cells near the run's own flow path (the traced main channel below the breach, which a road
    crosses on a bridge or a culvert the DEM cannot show; burning it would dam the breach);
  * raises larger than MAX_RAISE_M (an overpass approach or a line drawn on the wrong road
    puts a hill top in the cell, not an embankment);
  * reads made before the wrapper is armed or while it is paused (the inflow search, the flow
    trace, the planning grid and the look past a domain edge read the plain DEM, so the domain
    the run picks does not depend on the burn).

The fine DEM is, in this order: the one the engineer names (CREST_BURN_DEM / the provider
setting), the run's own DEM when its pixel is already 2 m or finer, the suite data folder's
local DEM (dem/, e.g. the statewide 1 m VRT) when it is that fine, else USGS 3DEP at 1 m through
the suite's terrain tile cache. Road and rail cells the data folder's DEM has no ground for are
read from USGS 3DEP too (3.195.0). GDAL's "max" resampling gives the per-cell maximum directly
from the fine raster, so a whole 1 m domain is never held in memory.

3.195.0: what a flood ran on. Each burned read leaves its "ground" (the raised cells, how many
cells had no 1 m ground, the source, the error). The run pins the ground its flood engine got
(`hold`): every later read of that grid returns it, the report is written from it, and the dam's
checkpoint keeps it (`pack_ground`), so a resumed run reports the burn its flood really has and
adds the depths to the ground they were computed on. When that flood lacks some of its roads, no
later stage on another grid (ANUGA's finer bed) gets them either. A checkpoint from before 3.195.0
does not have the ground; it is read back from the flood's own input deck (`recover`).

Pure numpy + GDAL; no QGIS.
"""
import base64
import contextlib
import math
import os
import time
import zlib

import numpy as np


# Boann 10.10.0: the burn itself (line_cells, guard_cells, burn and their constants) lives in
# Boann's grid package (crest.py), so a standalone Boann case and this Runner burn the same way
from .metalterrain.crest import (MIN_CELL_M, FINE_MAX_PX_M, MAX_RAISE_M,
                                 PATH_GUARD_CELLS, BRIDGE_GUARD_CELLS, line_cells, guard_cells,
                                 burn)
from . import geotiff_crs as GCRS
GCRS.install_boann_geotiff11()
_SHARED = (MAX_RAISE_M, PATH_GUARD_CELLS, BRIDGE_GUARD_CELLS)   # kept as this module's names
CHUNK_CELLS = 256          # fine reads are made in blocks of this many model cells square
RETRY_WAIT_S = (10.0, 30.0, 60.0)  # 3DEP 1 m tile retries (USGS gateway errors are common)
GROUND_MAX_M = 9000.0      # above this a fine value is no ground (an undeclared no-data value)
SAME_M = 0.002             # two model elevations are the same (a deck holds millimetres)
FT = 0.3048

SRC_PARAMETER = "parameter"
SRC_RUN_DEM = "run DEM"
SRC_SUITE_DEM = "suite data folder DEM"
SRC_3DEP = "USGS 3DEP 1 m (terrain cache)"
SRC_DECK = "the flood's own input file, made before Runner 3.195.0"
NOT_READ = "the 1 m ground was not read when this flood was made"
NOT_SEEN = ("no raised road is known there, and the 1 m ground could not be read when this run was "
            "first resumed")


def _no_overviews(gdal, kw):
    """gdalwarp -ovr NONE: read the full-resolution 1 m cells, never the source's overviews (a
    VRT of 3DEP COG tiles exposes their overviews, and GDAL would otherwise read the 8 m level
    for a 10 m target - the "maximum" would then be of pre-averaged ground)."""
    try:
        import inspect
        if "overviewLevel" in inspect.signature(gdal.WarpOptions).parameters:
            kw["overviewLevel"] = "NONE"
            return kw
    except (TypeError, ValueError, AttributeError):
        pass
    kw["options"] = list(kw.get("options") or []) + ["-ovr", "NONE"]
    return kw


def pixel_m(path):
    """A raster's pixel size in metres (None when unknown); degrees at its centre latitude."""
    from .gdal_io import _gdal, GS
    gdal, osr = _gdal()
    ds = GS.open_raster(path)
    gt = ds.GetGeoTransform()
    px = min(abs(gt[1]), abs(gt[5]))
    wkt = ds.GetProjection()
    if not wkt:
        return None
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    if srs.IsGeographic():
        lat = gt[3] + gt[5] * ds.RasterYSize / 2.0
        return float(px * 111320.0 * max(math.cos(math.radians(lat)), 0.1))
    return float(px * (srs.GetLinearUnits() or 1.0))


def _run_dem_px(terrain_src):
    px = getattr(terrain_src, "src_cell_m", None)
    if px:
        return float(px)
    fn = getattr(terrain_src, "native_cell_m", None)
    try:
        return float(fn()) if fn else None
    except Exception:                                              # noqa
        return None


class FineSource:
    """Per-model-cell maximum of a fine DEM file (GDAL warp, resampleAlg "max"); NaN where the
    file has no ground. `fallback`: another source for those cells, or None."""

    fallback = None

    def __init__(self, path, work_srs, z_to_m=1.0, label="", nodata=None):
        self.path = path
        self.work_srs = work_srs
        self.z_to_m = float(z_to_m or 1.0)
        self.label = label or path
        self.nodata = nodata

    def max_grid(self, bounds, cell, shape):
        from .gdal_io import _gdal, GS, NODATA
        from .warp_opts import no_vshift      # 3.195.0: a DEM in feet is converted once, below
        gdal, _ = _gdal()
        ny, nx = shape
        opts = gdal.WarpOptions(**no_vshift(gdal, _no_overviews(gdal, dict(
            format="MEM", dstSRS=self.work_srs, outputBounds=bounds, width=nx, height=ny,
            resampleAlg="max", dstNodata=NODATA, srcNodata=self.nodata,
            outputType=gdal.GDT_Float32, multithread=True))))
        out = GS.checked(gdal.Warp("", self.path, options=opts),
                         "reading the 1 m crest DEM {}".format(self.path))
        a = out.GetRasterBand(1).ReadAsArray().astype(np.float64)
        a[a == NODATA] = np.nan
        a[a < -1000] = np.nan
        return a * self.z_to_m


class ThreeDepSource:
    """USGS 3DEP at 1 m through the suite's terrain tile cache (EPSG:5070 tiles, downloaded once
    into <data folder>/terrain/<service>_1m/ and shared with every other tool). `patient` False
    (3.195.0, the fallback of a local DEM): no waiting and trying again, and two requests in a
    row that fail end the read, so a PC without internet does not wait for it."""

    CELL = 1.0
    remote = True

    def __init__(self, data_folder, work_srs, http_get=None, cancel=None, log=None, patient=True):
        from ..damsuite import services as SV
        from ..damsuite import suitedata as SD
        self.SV, self.SD = SV, SD
        self.data_folder = data_folder
        self.work_srs = work_srs
        self.http_get = http_get or SV.urllib_get
        self.patient = patient
        self.cancel = cancel
        self.log = log or (lambda m: None)
        self.label = SRC_3DEP
        self.service = None
        for s in getattr(SV, "BUILTIN", []):
            if s.get("id") == "usgs_3dep_image":
                self.service = dict(s)
        if self.service is None:
            self.service = {"id": "usgs_3dep_image", "kind": "arcgis_image",
                            "name": "USGS 3DEP elevation (ImageServer)",
                            "url": "https://elevation.nationalmap.gov/arcgis/rest/services/"
                                   "3DEPElevation/ImageServer"}
        self.fetched = 0
        self.cached = 0
        self.sleep = time.sleep

    def _box_5070(self, bounds):
        from .gdal_io import _gdal
        _, osr = _gdal()
        a, b = osr.SpatialReference(), osr.SpatialReference()
        a.SetFromUserInput(self.work_srs)
        b.ImportFromEPSG(5070)
        for s in (a, b):
            try:
                s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            except Exception:                                      # noqa - GDAL 2
                pass
        tr = osr.CoordinateTransformation(a, b)
        x0, y0, x1, y1 = bounds
        xs, ys = [], []
        for t in np.linspace(0.0, 1.0, 5):
            for (x, y) in ((x0 + t * (x1 - x0), y0), (x0 + t * (x1 - x0), y1),
                           (x0, y0 + t * (y1 - y0)), (x1, y0 + t * (y1 - y0))):
                p = tr.TransformPoint(float(x), float(y))
                xs.append(p[0])
                ys.append(p[1])
        pad = 4.0
        return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)

    def _get_or_stop(self):
        """http_get that asks no more after two failures in a row."""
        failed = []

        def get(url):
            if len(failed) >= 2:
                raise OSError(failed[-1])
            try:
                answer = self.http_get(url)
            except Exception as e:
                failed.append(str(e))
                raise
            failed.clear()
            return answer
        return get

    def max_grid(self, bounds, cell, shape, offline=""):
        """`offline`, why a read failed: no request, only the tiles on disk; NaN where there is
        none."""
        from ..damsuite import terrain_cache as TC
        root = os.path.join(self.data_folder, self.SD.TERRAIN)
        cdir = TC.cache_dir(root, self.service["id"], self.CELL)
        os.makedirs(cdir, exist_ok=True)
        # the process is in the name: a batch runs neighbouring dams side by side
        vrt = os.path.join(cdir, "crestburn_{}_{}.vrt".format(
            os.getpid(), abs(hash((bounds, cell))) % 10 ** 10))
        box = self._box_5070(bounds)
        res = {}
        if offline:
            tiles = [(TC.tile_path(cdir, i, j), tb) for i, j, tb in TC.tiles_for(box, self.CELL)]
            tiles = [t for t in tiles if os.path.isfile(t[0])]
            if not tiles:
                raise OSError(offline)
            TC.write_vrt(vrt, tiles, self.CELL, box)
        waits = RETRY_WAIT_S if self.patient else ()
        http_get = self.http_get if self.patient else self._get_or_stop()
        for attempt in range(0 if offline else len(waits) + 1):
            try:
                res = TC.get(box, self.CELL, cdir, TC.fetcher_for(self.service, http_get),
                             vrt, cancel=self.cancel, log=self.log)
                break
            except TC.TerrainError as e:
                # USGS often answers 502 / 504 for a while; tiles that did arrive stay in the
                # cache, so a retry fetches only the missing ones.
                if attempt >= len(waits) or (self.cancel and self.cancel()):
                    raise
                wait = waits[attempt]
                self.log("Crest burn: 1 m tiles failed ({}); trying again in {:g} s".format(
                    str(e)[:120], wait))
                self.sleep(wait)
        self.fetched += int(res.get("fetched") or 0)
        self.cached += int(res.get("cached") or 0)
        try:
            return FineSource(vrt, self.work_srs, 1.0, self.label,
                              nodata=TC.NODATA).max_grid(bounds, cell, shape)
        finally:
            try:
                os.remove(vrt)
            except OSError:
                pass


def pick_source(explicit, terrain_src, work_srs, data_folder="", http_get=None, cancel=None,
                log=None, allow_download=True):
    """(source or None, note): where the 1 m crest elevations come from (see the module text)."""
    from . import gdal_io

    def file_source(path, how):
        try:
            z, _note = gdal_io.z_to_m_factor(path, gdal_io.Z_AUTO)
        except ValueError:            # no unit recorded (DamSafety refuses to guess for a run)
            guess = getattr(gdal_io, "z_factor_or_guess", None)
            z = guess(path)[0] if guess else 1.0
            how = "{}, unit not recorded: x{:g} to metres".format(how, z)
        px = pixel_m(path)
        ds = gdal_io.GS.open_raster(path)
        nd = ds.GetRasterBand(1).GetNoDataValue()
        ds = None
        # a wrong unit guess makes every raise implausible (x3.28) and MAX_RAISE_M drops them
        return FineSource(path, work_srs, z, "{} ({})".format(how, path), nodata=nd), px

    if explicit:
        if not os.path.exists(explicit):
            return None, "the crest-burn DEM {} does not exist".format(explicit)
        src, px = file_source(explicit, SRC_PARAMETER)
        if px and px > FINE_MAX_PX_M:
            return None, ("the crest-burn DEM {} has {:.1f} m pixels; it needs {:g} m or finer"
                          .format(explicit, px, FINE_MAX_PX_M))
        return src, src.label
    run_dem = getattr(terrain_src, "dem_path", None)
    px = _run_dem_px(terrain_src)
    if run_dem and px and px <= FINE_MAX_PX_M:
        src = FineSource(run_dem, work_srs, getattr(terrain_src, "z_to_m", 1.0),
                         "{} ({})".format(SRC_RUN_DEM, run_dem),
                         nodata=getattr(terrain_src, "src_nodata", None))
        return src, src.label
    if data_folder:
        try:
            from ..damsuite import suitedata as SD
            local = SD.local_dem(data_folder)
        except Exception:                                          # noqa
            local = ""
        if local:
            try:
                src, lpx = file_source(local, SRC_SUITE_DEM)
                if lpx and lpx <= FINE_MAX_PX_M:
                    if allow_download:       # 3.195.0: it may not reach this dam
                        src.fallback = ThreeDepSource(data_folder, work_srs, http_get, cancel, log,
                                                      patient=False)
                    return src, src.label
            except Exception:                                      # noqa - fall through
                pass
        if allow_download:
            src = ThreeDepSource(data_folder, work_srs, http_get, cancel, log)
            return src, src.label
    return None, ("no 1 m terrain: give a crest-burn DEM, use a 1 m DEM for the run, or set "
                  "the suite data folder so USGS 3DEP 1 m can be downloaded")


def _grid_key(x0, y0, cell, shape):
    return (round(float(x0), 3), round(float(y0), 3), round(float(cell), 6),
            int(shape[0]), int(shape[1]))


def pack_ground(ground):
    """A ground (CrestBurnTerrain.hold) as plain JSON, the raised elevations bit for bit."""
    raw = (np.asarray(ground["cells"], dtype="<i8").tobytes()
           + np.asarray(ground["z"], dtype="<f8").tobytes()
           + np.asarray(ground["gaps"], dtype="<i8").tobytes())
    return {"grid": list(ground["grid"]), "stats": dict(ground["stats"]),
            "source": ground["source"], "error": ground["error"],
            "cells": base64.b64encode(zlib.compress(raw)).decode("ascii")}


def unpack_ground(saved):
    """pack_ground read back, or None when there is none or it cannot be read."""
    try:
        x0, y0, cell, ny, nx = saved["grid"]
        raw = zlib.decompress(base64.b64decode(saved["cells"]))
        st = saved["stats"]
        n, m = st["raised"], st["fine_missing"]
        if min(n, m) < 0 or len(raw) != 8 * (2 * n + m) or st["needed"] < m:
            return None
        ground = {"grid": _grid_key(x0, y0, cell, (ny, nx)), "stats": dict(saved["stats"]),
                  "source": str(saved["source"]), "error": str(saved["error"]),
                  "cells": np.frombuffer(raw, dtype="<i8", count=n).astype(np.int64),
                  "z": np.frombuffer(raw, dtype="<f8", count=n, offset=8 * n).astype(np.float64),
                  "gaps": np.frombuffer(raw, dtype="<i8", offset=16 * n).astype(np.int64)}
        at = np.concatenate([ground["cells"], ground["gaps"], [0]])
        return ground if 0 <= at.min() and at.max() < ny * nx else None
    except Exception:                                              # noqa - as if there were none
        return None


def _raises(rise):
    """What `burn` says of the raises (m) of the cells it raised."""
    return {"raised": len(rise), "mean_raise_m": float(rise.mean()) if len(rise) else 0.0,
            "max_raise_m": float(rise.max()) if len(rise) else 0.0}


class CrestBurnTerrain:
    """terrain_src wrapper; see the module text. `arm(paths, bridges)` switches it on once the
    run has traced its flow path; until then reads pass straight through. `fine` None: there is
    no 1 m source (`why` says so) and every read leaves the DEM as it is."""

    def __init__(self, base, lines, fine, log=None, why=""):
        self.base = base
        self.lines = [np.asarray(ln, dtype=float) for ln in (lines or []) if len(ln) >= 2]
        self.fine = fine
        self.why = why
        self.log = log or (lambda m: None)
        self.armed = False
        self.paths = []
        self.bridges = []
        self._blocks = {}           # (source, lattice, first row and column, shape) -> fine max
        self._down = {}             # web source -> why it is not asked again
        self._ground = {}           # grid -> the ground of its last read
        self._held = {}             # grid -> the ground a flood ran on (hold)
        self.flood = None           # the ground of the breach flood, once it is known
        self.unknown = ""           # why nobody can tell what the flood ran on (recover)
        self.stats = {}             # cell -> stats of the last read at that cell
        self.errors = []
        self.z_to_m = getattr(base, "z_to_m", 1.0)
        self.z_note = getattr(base, "z_note", "")
        self.src_cell_m = getattr(base, "src_cell_m", None)

    def arm(self, paths=(), bridges=()):
        self.paths = [np.asarray(p, dtype=float) for p in paths or () if p is not None and len(p)]
        self.bridges = list(bridges or ())
        self.armed = True

    @contextlib.contextmanager
    def paused(self):
        """Reads pass straight through: the look past a domain edge, and the near-dam run, which
        wraps this source in a burn of its own."""
        armed, self.armed = self.armed, False
        try:
            yield
        finally:
            self.armed = armed

    def _block(self, source, lattice, row, col, shape):
        """(per-cell max or None, "" or why) of one block of cells of `source`. A block is read
        once, and a run never stops for one that fails. A web source is then not asked again (the
        run's own one until the next grid, the fallback for the whole run) and gives what it has
        on disk."""
        cell, ox, oy = lattice
        key = (source is self.fine, lattice, row, col, shape)
        if key not in self._blocks:
            box = (ox + col * cell, -(oy + (row + shape[0]) * cell),
                   ox + (col + shape[1]) * cell, -(oy + row * cell))
            if source not in self._down:
                try:
                    self._blocks[key] = source.max_grid(box, cell, shape)
                    return self._blocks[key], ""
                except Exception as e:                             # noqa - never stop the run
                    msg = "{}: {}".format(type(e).__name__, e)
                if msg not in self.errors:
                    self.errors.append(msg)
                    self.log("Crest burn: the 1 m ground could not be read: " + msg)
                if source is self.fine and not getattr(source, "remote", False):
                    return None, msg
                self._down[source] = msg
            down = self._down[source]
            try:
                return source.max_grid(box, cell, shape, offline=down), down
            except Exception:                                      # noqa - nothing on disk
                return None, down
        return self._blocks[key], ""

    def _fine_max(self, g, need):
        """(the 1 m maximum in each cell of g's grid that `need` asks for, NaN where there is no
        1 m ground; how many of them the fallback gave; "" or why ground could not be read).

        The source is read in blocks of CHUNK_CELLS on a lattice of whole cells, so domain growth
        reuses them, and of a block only the box of the cells that are needed; the fallback only
        for the cells the source has no ground for."""
        cell = g.dx
        col0, row0 = (int(math.floor(v / cell + 1e-6)) for v in (g.x0, -g.y0))
        # a grid that is not on whole cells has a lattice of its own
        ox, oy = (0.0 if abs(v) < 1e-6 * cell else v
                  for v in (g.x0 - col0 * cell, -g.y0 - row0 * cell))
        lattice = (cell, ox, oy)
        # blocks of another lattice of these cells are of no use any more
        self._blocks = {k: v for k, v in self._blocks.items() if k[1] == lattice or k[1][0] != cell}
        out = np.full(g.data.shape, np.nan)
        other = getattr(self.fine, "fallback", None)
        self._down.pop(self.fine, None)
        filled, error = 0, ""
        C = CHUNK_CELLS
        ny, nx = g.data.shape
        for ic in range(col0 // C, (col0 + nx - 1) // C + 1):
            for ir in range(row0 // C, (row0 + ny - 1) // C + 1):
                block = np.s_[max(0, ir * C - row0): min(ny, (ir + 1) * C - row0),
                              max(0, ic * C - col0): min(nx, (ic + 1) * C - col0)]
                for source in (self.fine, other):
                    rr, cc = np.nonzero(need[block] & ~np.isfinite(out[block]))
                    if source is None or not len(rr):
                        continue
                    r0, c0 = block[0].start + int(rr.min()), block[1].start + int(cc.min())
                    r1, c1 = block[0].start + int(rr.max()) + 1, block[1].start + int(cc.max()) + 1
                    a, err = self._block(source, lattice, row0 + r0, col0 + c0, (r1 - r0, c1 - c0))
                    error = error or err
                    if a is None:
                        continue
                    box = np.s_[r0:r1, c0:c1]
                    with np.errstate(invalid="ignore"):
                        # a gap in a mosaic of tiles with no no-data value reads 0, far below the
                        # cell's own average: that is no ground
                        use = (need[box] & ~np.isfinite(out[box]) & (a < GROUND_MAX_M)
                               & (a >= g.data[box] - MAX_RAISE_M))
                    out[box][use] = a[use]
                    if source is other:
                        filled += int(use.sum())
        return out, filled, error

    def _road(self, g):
        """(road and rail cells of g's grid, the guarded cells, the cells to raise)."""
        mask = line_cells(g.data.shape, g.x0, g.y0, g.dx, self.lines)
        keep = np.zeros(mask.shape, dtype=bool)
        if mask.any():
            keep = guard_cells(g.data.shape, g.x0, g.y0, g.dx, self.paths, self.bridges)
        return mask, keep, mask & ~keep & g.valid()

    def _burned(self, g):
        """The ground of one read of g's grid (see the module text); g is not changed."""
        mask, keep, need = self._road(g)
        source, filled, error = getattr(self.fine, "label", ""), 0, ""
        fm = np.full(g.data.shape, np.nan)
        if self.fine is None:
            error = self.why or "no 1 m terrain"
        elif need.any():
            fm, filled, error = self._fine_max(g, need)
        out, st = burn(g.data, fm, mask, keep)
        gaps = np.flatnonzero(need & ~np.isfinite(fm))
        st["needed"] = int(need.sum())
        st["fine_missing"] = len(gaps)
        st["from_fallback"] = filled
        if filled:
            label = self.fine.fallback.label
            source = label if filled + len(gaps) == st["needed"] else (
                "{}, and {} for the {:,} cells it does not cover".format(source, label, filled))
        cells = np.flatnonzero(np.isfinite(out) & (out != g.data))
        return {"grid": _grid_key(g.x0, g.y0, g.dx, g.data.shape), "stats": st,
                "source": source, "error": error if len(gaps) else "",
                "cells": cells, "z": out.flat[cells], "gaps": gaps, "road": np.flatnonzero(need)}

    def _as_flood(self, g, ground):
        """`ground` of g's grid, which is finer, without the roads the flood lacks: a cell that
        touches a flood cell with no 1 m ground, and none that is raised, is not raised. All four
        corners count, because the two grids need not nest: a road along the edge of a flood cell
        crosses finer cells whose centre is in the next one."""
        if not len(self.flood["gaps"]):
            return ground
        x0, y0, cell, ny, nx = self.flood["grid"]
        row, col = np.divmod(ground["cells"], g.data.shape[1])
        lacks, has = np.zeros((2, len(row)), dtype=bool)
        for down in (0.01, 0.99):
            for right in (0.01, 0.99):
                c = np.floor((g.x0 + (col + right) * g.dx - x0) / cell).astype(np.int64)
                r = np.floor((y0 - g.y0 + (row + down) * g.dx) / cell).astype(np.int64)
                at = np.where((c >= 0) & (c < nx) & (r >= 0) & (r < ny), r * nx + c, -1)
                lacks |= np.isin(at, self.flood["gaps"])
                has |= np.isin(at, self.flood["cells"])
        ok = has | ~lacks
        cells, z = ground["cells"][ok], ground["z"][ok]
        return dict(ground, cells=cells, z=z,
                    stats=dict(ground["stats"], **_raises(z - g.data.flat[cells])))

    def read(self, bounds, cell):
        g = self.base.read(bounds, cell)
        if not self.armed or cell < MIN_CELL_M or not self.lines:
            return g
        key = _grid_key(g.x0, g.y0, g.dx, g.data.shape)
        ground = self._held.get(key)
        if ground is None:
            flood = self.flood
            if flood is not None and flood["stats"]["fine_missing"] and not len(flood["cells"]):
                return g            # the flood has no raised roads: no other stage gets them
            ground = self._burned(g)
            if flood is not None:
                ground = self._as_flood(g, ground)
            self._ground[key] = ground
        if len(ground["cells"]):
            g.data = g.data.copy()
            g.data.flat[ground["cells"]] = ground["z"]
        if ground["stats"]["line_cells"]:
            self.stats[round(cell, 3)] = ground["stats"]
        return g

    def ground(self, g):
        """The ground of g's grid as it was last read, or None (the burn did not look at it: a
        cell finer than MIN_CELL_M, or a read before `arm`)."""
        key = _grid_key(g.x0, g.y0, g.dx, g.data.shape)
        return self._held.get(key) or self._ground.get(key)

    def hold(self, g):
        """Pin the ground of g's grid as it was last read, because a flood runs on it: every
        later read of the grid (the no-breach flood, ANUGA, the DEM-edits record) returns the
        same ground, burned or not. Returns it, or None."""
        ground = self.ground(g)
        if ground is not None:
            self.restore(ground)
        return ground

    def restore(self, ground):
        """Pin a ground kept in a checkpoint (unpack_ground)."""
        self._held[ground["grid"]] = ground

    def recover(self, bounds, cell, deck, edited=None, bare=None, off=False):
        """Pin the ground of a finished flood whose checkpoint does not keep it (made before
        3.195.0). `deck`, the ground its engine read (an array, or None), decides: a road cell
        was raised when it stands there above the DEM and above `bare`, the same deck without the
        burn (a DEM edit or a raised dam crest lifts a cell too), up to where it stands without
        what the DEM edits add (a building stands on the road; `edited` is `bare` before the dam
        crest is raised). Today's 1 m ground only tells how high a road was before a structure
        was cut into it, and which cells at the DEM's own height should have been raised. `off`:
        that run said it had no 1 m source, which counts when the deck cannot tell. `unknown`
        says why when nobody can."""
        g = self.base.read(bounds, cell)
        now = self.hold(self.read(bounds, cell))
        if now is None or not now["stats"]["needed"]:
            return
        road = np.flatnonzero(self._road(g)[2])
        plain, burned = g.data.flat[road], g.data.copy()
        burned.flat[now["cells"]] = now["z"]
        burned = burned.flat[road]
        if deck is not None and deck.shape == g.data.shape:
            had = deck.flat[road]
        elif off:
            had = plain
        else:
            # today's ground stays pinned, as every version loaded it: that run had a 1 m source,
            # so raised roads are likelier than none. The report says that it is not known.
            self.unknown = "the ground its engine read is no longer in the model folder"
            return
        least = plain if bare is None else np.fmax(plain, bare.flat[road])
        up = (had > least + SAME_M) & (had <= least + MAX_RAISE_M + SAME_M)
        same = np.abs(had - burned) <= SAME_M              # a deck holds millimetres
        changed = ~up & (np.abs(had - plain) > SAME_M)     # cut or edited after the burn
        added = 0.0 if edited is None else np.fmax(edited.flat[road] - plain, 0.0)
        z = np.where(up & ~same, had - added, plain)
        if up.any():
            z = np.where((up & same) | changed, burned, z)
        elif not off and now["stats"]["fine_missing"] == len(road):
            self.unknown = "the 1 m ground cannot be read now ({})".format(
                now["error"] or "it has no ground at the roads and railways")
            return
        raised = z != plain
        should = ~raised & (burned > plain + SAME_M)
        lacks = should | (~raised & np.isin(road, now["gaps"]))
        if raised.any():                                   # that ground was there: cut, not missing
            lacks &= should | ~changed
        elif lacks.any():
            lacks[:] = True
        s = dict(now["stats"], from_fallback=0, fine_missing=int(lacks.sum()),
                 **_raises((z - plain)[raised]))
        source = ""
        if raised.any():
            s["skipped_over_max"] = 0                      # that of today's 1 m ground
            source = SRC_DECK if now["stats"]["from_fallback"] or not same[up].all() else (
                now["source"])
        self.restore({"grid": now["grid"], "stats": s, "source": source,
                      "error": NOT_READ if should.any() else NOT_SEEN if lacks.any() else "",
                      "cells": road[raised], "z": z[raised], "gaps": road[lacks]})

    def __getattr__(self, name):          # anything else the source offers
        if name == "base":
            raise AttributeError(name)
        return getattr(self.base, name)


def bridge_points(crossings):
    """(x, y, half span m) of the inventory crossings that are bridges (gaps.py dicts)."""
    out = []
    for c in crossings or []:
        try:
            if str(c.get("kind", "")).lower() != "bridge":
                continue
            span = float(c.get("span_ft") or 0.0) * FT
            out.append((float(c["x"]), float(c["y"]), span / 2.0))
        except (TypeError, ValueError, KeyError):
            continue
    return out
