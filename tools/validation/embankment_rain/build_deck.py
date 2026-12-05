#!/usr/bin/env python3
"""Embankment rain test: a pond held by the I-94 fill east of Casselton, ND, on ND QL2 lidar.

Checks in 2-D, on real ground, that a solver does not push ponded water over a road embankment it
never reaches (the 1-D "pond below a wet crest" bench, on real terrain with a diagonal-free but
graded crest, a two-carriageway fill and no culverts in the DEM). Three cases:

  A  pond at rest: every cell north of the crest line that lies below (lowest crest - 0.3 m) is
     filled to that level. No rain, 6 h. Nothing should move.
  B  rain: the same pond, 25 mm/h for 1 h then 5 h dry. The pond stays below the crest, so the
     only water that may cross the crest line is rain that fell on the crest cells themselves.
  C  overtop (control): pond 0.1 m below the crest, 50 mm/h for 2 h, 4 h in all. The pond does
     overtop; the crossing must start when the pond reaches the crest, not before.

All four edges are closed (walls), so the deck is a closed box fed only by rain.

The crest line is, for each grid column, the highest cell in a band around the I-94 centreline.
North of it is the pond side, south of it the dry side. build_deck.py writes crest.json with the
crest row of each column, its elevation and the pond level; score.py reads it.

Terrain: the ND QL2 1 m lidar tiles (lidar.dwr.nd.gov, NAD83(NSRS2007) / UTM 14N) averaged to
--dx metres. Pass --dem to use a local mosaic or VRT of those tiles instead of downloading.

usage: build_deck.py --out DIR --case A|B|C --dx 5 [--dem PATH] [--cache DIR]
"""
import argparse
import json
import os
import sys
import urllib.request
import zipfile

import numpy as np

# The box: 2 x 2 km on I-94 between the Casselton interchange (X ~636300) and the County 11
# interchange (X ~640300). The fill grades down eastward from ~284.5 m to a ~281.7 m sag at the
# east end of the box; the section-line road at X 638760 meets the fill but does not cut it.
BOX = (638000.0, 5192050.0, 640000.0, 5194050.0)     # xmin, ymin, xmax, ymax (EPSG:26914 m)
CREST_Y = 5193040.0                                  # approximate I-94 centreline northing
BAND = 80.0                                          # crest search half-width (m)
TILES = ("06365192", "06385192", "06405192", "06365194", "06385194", "06405194")
TILE_URL = ("https://lidar.dwr.nd.gov/mapdata/LiDAR_NorthDakota_QL2/Phase8/Block_E-2813/"
            "DEM_Imagine/dem{}.zip")

CASES = {
    #     freeboard (m), rain [(mm/h, start h, end h)], sim (h), saveint (s)
    "A": dict(freeboard=0.3, rain=[], sim_h=6.0, saveint=600.0),
    "B": dict(freeboard=0.3, rain=[(25.0, 0.0, 1.0)], sim_h=6.0, saveint=300.0),
    "C": dict(freeboard=0.1, rain=[(50.0, 0.0, 2.0)], sim_h=4.0, saveint=120.0),
}
MANNING_N = 0.05


def fetch_tiles(cache):
    """Download and unzip the ND QL2 DEM tiles over the box; returns the .img paths."""
    os.makedirs(cache, exist_ok=True)
    out = []
    for t in TILES:
        z = os.path.join(cache, "dem{}.zip".format(t))
        d = os.path.join(cache, "dem{}".format(t))
        img = os.path.join(d, "dem{}.img".format(t))
        if not os.path.isfile(img):
            if not os.path.isfile(z):
                req = urllib.request.Request(TILE_URL.format(t),
                                             headers={"User-Agent": "boann-validation"})
                with urllib.request.urlopen(req, timeout=300) as r, open(z + ".part", "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                os.replace(z + ".part", z)
            with zipfile.ZipFile(z) as zf:
                for m in zf.namelist():
                    if os.path.isabs(m) or ".." in m.replace("\\", "/").split("/"):
                        raise ValueError("unsafe member {} in {}".format(m, z))
                zf.extractall(d)
        out.append(img)
    return out


def terrain(dem, dx):
    from osgeo import gdal
    gdal.UseExceptions()
    ds = gdal.Warp("/vsimem/emb.tif", dem, outputBounds=BOX, xRes=dx, yRes=dx,
                   resampleAlg="average", dstNodata=-9999)
    z = ds.ReadAsArray().astype(np.float64)
    gdal.Unlink("/vsimem/emb.tif")
    if (z <= -9000).any():
        raise ValueError("the DEM has {} NoData cells in the box".format(int((z <= -9000).sum())))
    return z


def band_rows(dx):
    """Grid rows of the I-94 band: seeds north of r0 are pond side, from r1 south dry side."""
    ymax = BOX[3]
    return (int(round((ymax - (CREST_Y + BAND)) / dx)),
            int(round((ymax - (CREST_Y - BAND)) / dx)))


def sides(z, r0, r1):
    """Split the box between the pond side (1, north) and the dry side (2, south) along the fill.

    Priority-flood watershed from labelled seeds: the north edge and the east / west edges north
    of the I-94 band are seeds of side 1, the south edge and the east / west edges south of it
    seeds of side 2. Each cell takes the label of the side that reaches it over the lowest path,
    so a cell on the fill's north slope belongs to the pond side, one on the south slope to the
    dry side, and the median between the carriageways to the side its lower carriageway faces.
    The spill elevation is where the two floods first meet: the lowest pass over the fill, which
    is the "lowest crest" of the test (a per-column maximum would miss a dip in one carriageway).
    Returns (labels, spill elevation, spill cell (row, col), crest mask = cells with a neighbour
    of the other side)."""
    import heapq
    ny, nx = z.shape
    lab = np.zeros((ny, nx), np.int8)
    heap = []
    for r in range(ny):
        for c in ((0, nx - 1) if 0 < r < ny - 1 else range(nx)):
            side = 1 if r < r0 else (2 if r >= r1 else 0)
            if side:
                lab[r, c] = side
                heapq.heappush(heap, (z[r, c], r, c))
    spill, where = None, None
    while heap:
        e, r, c = heapq.heappop(heap)
        for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if 0 <= rr < ny and 0 <= cc < nx:
                if lab[rr, cc] == 0:
                    lab[rr, cc] = lab[r, c]
                    heapq.heappush(heap, (max(e, z[rr, cc]), rr, cc))
                elif lab[rr, cc] != lab[r, c] and spill is None:
                    spill = max(e, z[rr, cc])
                    where = (rr, cc) if z[rr, cc] >= z[r, c] else (r, c)
    other = np.zeros((ny, nx), bool)
    other[1:] |= lab[1:] != lab[:-1]
    other[:-1] |= lab[:-1] != lab[1:]
    other[:, 1:] |= lab[:, 1:] != lab[:, :-1]
    other[:, :-1] |= lab[:, :-1] != lab[:, 1:]
    return lab, float(spill), where, other


def pond_below(z, lab, level):
    """Cells of the pond side connected to the north edge through ground below level."""
    from collections import deque
    ny, nx = z.shape
    pond = np.zeros((ny, nx), bool)
    q = deque((0, c) for c in range(nx) if z[0, c] < level)
    for r, c in q:
        pond[r, c] = True
    while q:
        r, c = q.popleft()
        for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if 0 <= rr < ny and 0 <= cc < nx and not pond[rr, cc] and lab[rr, cc] == 1 \
                    and z[rr, cc] < level:
                pond[rr, cc] = True
                q.append((rr, cc))
    return pond


def write_asc(path, a, dx, fmt):
    ny, nx = a.shape
    with open(path, "w") as f:
        f.write("ncols {}\nnrows {}\nxllcorner {:.3f}\nyllcorner {:.3f}\ncellsize {}\n"
                "NODATA_value -9999\n".format(nx, ny, BOX[0], BOX[1], dx))
        np.savetxt(f, a, fmt=fmt)


def write_rain(path, rain, sim_s):
    """LISFLOOD-FP .rain: step changes as pairs of points (linear between points)."""
    pts = [(0.0, 0.0)]
    for mmh, h0, h1 in rain:
        t0, t1 = h0 * 3600.0, h1 * 3600.0
        pts += [(t0, mmh), (t1, mmh), (t1 + 1.0, 0.0)]
    pts.append((sim_s + 3600.0, 0.0))
    pts = sorted(dict(pts).items())                 # later entries win at equal times
    with open(path, "w") as f:
        f.write("embankment rain test\n{} seconds\n".format(len(pts)))
        for t, v in pts:
            f.write("{:g} {:g}\n".format(v, t))


def build(out, case, dx, dem):
    cfg = CASES[case]
    z = np.round(terrain(dem, dx), 4)               # as written, so z + h is level exactly
    lab, spill, (sr, sc), crest = sides(z, *band_rows(dx))
    level = round(spill - cfg["freeboard"], 4)
    ny, nx = z.shape
    pond = pond_below(z, lab, level)
    h = np.round(np.where(pond, level - z, 0.0), 4)
    os.makedirs(out, exist_ok=True)
    write_asc(os.path.join(out, "dem.asc"), z, dx, "%.4f")
    write_asc(os.path.join(out, "start.wd"), h, dx, "%.4f")
    write_asc(os.path.join(out, "side.asc"), lab + 2 * crest, dx, "%d")   # 1/2 side, +2 crest
    sim = cfg["sim_h"] * 3600.0
    par = ["DEMfile dem.asc", "startfile start.wd", "resroot run", "dirroot results",
           "sim_time {:.1f}".format(sim), "initial_tstep 10",
           "massint {:.1f}".format(cfg["saveint"]),
           "saveint {:.1f}".format(cfg["saveint"]), "fpfric {}".format(MANNING_N)]
    if cfg["rain"]:
        write_rain(os.path.join(out, "case.rain"), cfg["rain"], sim)
        par.append("rainfall case.rain")
    with open(os.path.join(out, "case.par"), "w") as f:
        f.write("\n".join(par) + "\n")
    meta = dict(case=case, dx=dx, box=BOX, epsg=26914, crest_y=CREST_Y, band=BAND,
                crest_min=round(spill, 4), crest_min_x=BOX[0] + (sc + 0.5) * dx,
                crest_min_y=BOX[3] - (sr + 0.5) * dx, crest_cells=int(crest.sum()),
                level=round(level, 4), freeboard=cfg["freeboard"], rain=cfg["rain"],
                sim_s=sim, saveint=cfg["saveint"], manning_n=MANNING_N,
                pond_cells=int((h > 0).sum()), pond_m3=round(float(h.sum()) * dx * dx, 1),
                pond_max_depth=round(float(h.max()), 3))
    with open(os.path.join(out, "crest.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", required=True)
    p.add_argument("--case", choices=sorted(CASES), required=True)
    p.add_argument("--dx", type=float, default=5.0)
    p.add_argument("--dem", help="local mosaic / VRT of the ND QL2 tiles (default: download)")
    p.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".cache", "boann_emb"))
    a = p.parse_args(argv)
    dem = a.dem
    if not dem:
        from osgeo import gdal
        gdal.UseExceptions()
        dem = os.path.join(a.cache, "mosaic.vrt")
        gdal.BuildVRT(dem, fetch_tiles(a.cache))
    m = build(a.out, a.case, a.dx, dem)
    print("case {} dx {:g} m: crest min {:.2f} m at X {:.0f}, pond level {:.2f} m, {} pond cells, "
          "{:.0f} m3, deepest {:.2f} m".format(m["case"], m["dx"], m["crest_min"], m["crest_min_x"],
                                              m["level"], m["pond_cells"], m["pond_m3"],
                                              m["pond_max_depth"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
