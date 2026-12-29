"""Ponds and dugouts from a LiDAR DEM and a water-body polygon (v0.12).

Pure numpy / scipy, no QGIS imports, so it is unit-tested outside QGIS.  Metres, square metres,
cubic metres, an equal-area grid (EPSG:5070).

WHAT IT DECIDES
  For one water body: is the water HELD ABOVE the surrounding ground (an embankment pond), or does
  it sit in a hole (a dugout) or a natural depression?  And how much water is above the natural
  ground, i.e. could run out if the embankment failed?

HOW
  1. Pool elevation: the flat water surface of a hydro-flattened DEM, else the shoreline.
  2. The ground around the water is cut into 16 compass sectors and bands of distance from the
     water edge.  In each sector the RIM is the highest band inside `crest_m` of the edge and the
     TOE is where the ground below the rim stops falling steeper than `face_deg` (the foot of the
     embankment face; natural slopes are gentler), searched up to `ring_m`.
  3. head(sector) = pool - toe.  A sector holds water above the ground ("impounds") when its head
     is at least `min_head_m` and its rim is not below the pool.  Impounded arc >= `min_arc_deg`
     -> embankment pond.
     A dam at the end of a long, narrow reservoir covers only a small arc seen from the middle of the
     water.  So under that arc the ground is also read straight out from every shore cell, with the
     same rim, toe and head and a face that falls at least twice `min_head_m`: an unbroken stretch of
     `min_run_m` (at least 3 cells) -> embankment pond too, with LOW confidence and a note, because a
     road or a natural bank beside lower ground looks the same.  A shorter stretch leaves the type but
     counts in step 4, so "no breach flood" is never said over a face that holds water.  Over that
     arc the shore is used only where its head is more than 1.5 times that of the sectors.
  4. The CREST (top of dam) is the lowest rim of the impounding sectors (the water would spill
     there); the natural GROUND the breach cuts down to is the lowest toe of those sectors.  (Of
     the stretches of shore, when those made it an embankment pond.)
     For a water body that impounds nothing the crest is the lowest rim of all sectors and the
     ground is the lowest toe, so only water held by a spoil rim or a lip counts.
  5. Storage: above the pool from the DEM (as tool 3), below the pool from the shoreline-slope
     proxy (as tool 3; the LiDAR cannot see below the water).  ABOVE-GRADE storage = storage at the
     crest minus storage at the ground level.  Below `release_min_m3` (or a breach height under
     `min_height_m`, which tool 5 would refuse) the water body has NO BREACH FLOOD.

Every threshold is a PondParams value the engineer chooses; the defaults are starting values, not
standards.  The result is a screening estimate of what the DEM shows, not a survey.
"""
import math
import warnings
from dataclasses import dataclass, field

import numpy as np

try:  # scipy ships with the QGIS bundles
    from scipy import ndimage as ndi
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
except Exception:  # pragma: no cover
    ndi = cKDTree = coo_matrix = connected_components = None

from . import storage as st

FT = 0.3048
AF_M3 = 1233.4818375
N_SECTORS = 16
SECTOR_DEG = 360.0 / N_SECTORS

T_EMBANKMENT = "embankment pond"
T_DUGOUT = "dugout"
T_DEPRESSION = "natural depression"
TYPES = (T_EMBANKMENT, T_DUGOUT, T_DEPRESSION)


@dataclass
class PondParams:
    """Engineer-chosen values. The defaults are starting values ("YOUR value" in the tool)."""
    ring_m: float = 60.0              # how far beyond the water edge to look for the toe
    crest_m: float = 25.0             # the rim is looked for within this distance of the edge
    min_head_m: float = 1.0 * FT      # water this far above the toe counts as held above grade
    min_arc_deg: float = 45.0         # impounded arc of the shore needed for an embankment pond
    min_run_m: float = 6.0            # ... or this much unbroken shore held by a face (step 3)
    face_deg: float = 8.0             # ground falling steeper than this below the rim is the face
    max_depth_m: float = 12.0 * FT    # assumed greatest water depth (the DEM cannot see it)
    dugout_slope_deg: float = 14.0    # bank steeper than this (or a spoil rim) = excavated
    release_min_m3: float = 0.1 * AF_M3   # less water than this above grade = no breach flood
    min_height_m: float = 0.3         # tool 5 will not route a breach lower than this
    flat_tol_m: float = 0.10          # water surface "flat" when its 10-90 % spread is below this
    shape_factor: float = 1.0         # below-pool calibration, as tool 3
    steps: int = 20


@dataclass
class PondResult:
    pond_type: str
    pool_m: float
    pool_method: str
    crest_m: float                    # top of dam (never below pool + min_height_m)
    ground_m: float                   # natural ground the breach cuts down to
    height_m: float                   # crest - ground (the breach height tool 5 uses)
    head_m: float                     # pool - ground (positive: water above the ground)
    freeboard_m: float                # crest - pool
    arc_deg: float                    # impounded part of the shore
    area_m2: float
    below_pool_m3: float
    above_pool_m3: float
    total_m3: float
    above_grade_m3: float
    max_depth_m: float
    shore_slope_deg: float
    bank_slope_deg: float
    crest_len_m: float
    no_flood: bool
    no_flood_reason: str
    breach_rc: tuple                  # (row, col) of the breach cell on the window grid, or None
    flow_az: float                    # degrees from north, clockwise, or None
    confidence: str
    notes: list = field(default_factory=list)
    curve: list = field(default_factory=list)       # [(elev_m, storage_m3), ...] pool -> crest
    sectors: list = field(default_factory=list)     # [(az_deg, rim_m, toe_m, head_m, impounds)]


def _need_scipy():
    if ndi is None:
        raise RuntimeError("scipy is required for the pond analysis")


def sector_of(rows, cols, r0, c0, n=N_SECTORS):
    """Compass sector (0 = north, clockwise) of cells seen from (r0, c0)."""
    dx = np.asarray(cols, float) - c0
    dy = -(np.asarray(rows, float) - r0)
    az = (np.degrees(np.arctan2(dx, dy)) + 360.0) % 360.0
    return np.minimum((az / (360.0 / n)).astype(int), n - 1)


def estimate_pool(dem, water, flat_tol_m=0.10):
    """(pool elevation, method text, spread). A hydro-flattened water surface is (nearly)
    constant: its median. Where the DEM water is not flat (small ponds are rarely flattened) the
    waterline is the polygon's edge cells: their median."""
    _need_scipy()
    ok = water & np.isfinite(dem)
    if not ok.any():
        raise ValueError("the water polygon does not overlap valid terrain")
    inner = ndi.binary_erosion(water) & np.isfinite(dem)
    vals = dem[inner] if inner.sum() >= 4 else dem[ok]
    spread = float(np.percentile(vals, 90) - np.percentile(vals, 10))
    if spread <= flat_tol_m:
        return float(np.median(vals)), "flat water surface in the DEM", spread
    edge = water & ~ndi.binary_erosion(water) & np.isfinite(dem)
    ev = dem[edge] if edge.any() else dem[ok]
    return float(np.median(ev)), "shoreline elevation (the DEM water is not flat)", spread


def depth_proxy(water, cell, slope_deg, max_depth_m, shape_factor=1.0):
    """Water depth (m) per cell: distance from shore x tan(slope), capped. The same proxy as
    storage.below_pool_volume (tool 3); 0 outside the water."""
    _need_scipy()
    dist = ndi.distance_transform_edt(water) * cell
    tan = math.tan(math.radians(max(slope_deg, 0.5)))
    return np.where(water, np.minimum(dist * tan, max_depth_m) * shape_factor, 0.0)


def _profile(dem, water, other, cell, centre, p):
    """Band medians of the ground around the water: Z[sector, band] and the cell bookkeeping."""
    bw = max(float(cell), 2.0)
    nb = max(1, int(math.ceil(p.ring_m / bw)))
    dist, (ir, ic) = ndi.distance_transform_edt(~water, return_indices=True)
    dist = dist * cell
    ring = (dist > 0) & (dist <= p.ring_m) & np.isfinite(dem)
    if other is not None:
        ring &= ~other
    rr, cc = np.nonzero(ring)
    sect = sector_of(rr, cc, *centre)
    band = np.clip(np.ceil(dist[rr, cc] / bw).astype(int) - 1, 0, nb - 1)
    key = sect * nb + band
    order = np.argsort(key, kind="stable")
    ks, zs = key[order], dem[rr, cc][order]
    Z = np.full(N_SECTORS * nb, np.nan)
    if ks.size:
        uniq, start = np.unique(ks, return_index=True)
        ends = np.append(start[1:], ks.size)
        for u, a, b in zip(uniq, start, ends):
            Z[u] = float(np.median(zs[a:b]))
    return {"Z": Z.reshape(N_SECTORS, nb), "bw": bw, "nb": nb, "rr": rr, "cc": cc, "sect": sect,
            "band": band, "ir": ir, "ic": ic}


def _rim_toe(row, near_k, bw, face_deg):
    """(rim, toe, rim band, toe band, still falling at the end) of one sector's band medians.

    The embankment FACE is a run of bands that each fall by at least bw * tan(face_deg) (natural
    slopes fall less), starting within `near_k` bands of the water; of several runs the one with
    the biggest total fall is the face. The rim is where that run starts (the outer edge of the
    crest), the toe where it ends. With no such run the sector has no face: rim = toe = the highest
    ground in the near zone."""
    valid = np.isfinite(row)
    if not valid[:near_k].any():
        return None
    n = len(row)
    step = bw * math.tan(math.radians(face_deg))
    falls = lambda i: i + 1 < n and np.isfinite(row[i]) and np.isfinite(row[i + 1]) and row[i] - row[i + 1] >= step
    best, k = None, 0
    while k < min(near_k, n - 1):
        if falls(k):
            k0 = k
            while falls(k):
                k += 1
            drop = float(row[k0] - row[k])
            if best is None or drop > best[0]:
                best = (drop, k0, k)
        k += 1
    if best is None:
        top = float(np.nanmax(row[:near_k]))
        k_rim = int(np.nonzero(row[:near_k] >= top - 0.05)[0].max())
        return float(row[k_rim]), float(row[k_rim]), k_rim, k_rim, False
    _drop, k0, k1 = best
    still_falling = bool(k1 == int(np.nonzero(valid)[0].max()) and (k1 + 1 >= n or not np.isfinite(row[k1 + 1])))
    return float(row[k0]), float(row[k1]), k0, k1, still_falling


def _shore_runs(dem, water, other, cell, pool, prof, p, void=None):
    """The unbroken stretches of shore that hold water above the ground, read point by point along
    the shore, longest first.

    A dam at the end of a long, narrow reservoir fills only a small part of one compass sector seen
    from the middle of the water, so that sector's band medians are those of the valley sides. From
    its own shore the dam is as plain as on a round pond: for each shore cell the ground is read
    straight out from the shore in the bands of _profile (as far as the next water), smoothed over
    the 3 nearest shore cells of the same bank, and given the same rim / toe / head test as a sector. The face must
    also fall twice the head: a single step on a natural hillside does not. `void`: the pond's own cells without a
    DEM value (not in `water`)."""
    bw, nb = prof["bw"], prof["nb"]
    if not (dem[prof["rr"], prof["cc"]] <= pool - p.min_head_m).any():
        return []                                              # no ground in reach is below the water
    er, ec = np.nonzero(water & ~ndi.binary_erosion(water))
    gr, gc = np.gradient(ndi.gaussian_filter(water.astype(float), 2.0))
    vr, vc = -gr[er, ec], -gc[er, ec]
    norm = np.hypot(vr, vc)
    ok = norm > 1e-3                                           # a one-cell channel has no way out
    if not ok.any():
        return []
    er, ec, vr, vc = er[ok], ec[ok], vr[ok] / norm[ok], vc[ok] / norm[ok]
    out = 0.5 + (np.arange(nb) + 0.5) * bw / cell              # cells from the shore cell
    fr, fc = er[:, None] + vr[:, None] * out, ec[:, None] + vc[:, None] * out
    R, C = np.rint(fr).astype(int), np.rint(fc).astype(int)
    inside = (R >= 0) & (R < dem.shape[0]) & (C >= 0) & (C < dem.shape[1])
    R, C = np.clip(R, 0, dem.shape[0] - 1), np.clip(C, 0, dem.shape[1] - 1)
    wet = water[R, C] if other is None else water[R, C] | other[R, C]
    past = np.maximum.accumulate(wet & np.maximum.accumulate(~wet, axis=1), axis=1)
    Z = ndi.map_coordinates(dem, [fr, fc], order=1, mode="nearest")
    Z = np.where(inside & ~wet & ~past, Z, np.nan)
    if er.size >= 3:
        at = np.column_stack([er, ec])
        q = cKDTree(at).query(at, k=min(9, er.size))[1]
        same = vr[q] * vr[:, None] + vc[q] * vc[:, None] > 0.0  # not the bank across a pond a few cells wide
        Z = np.where((same & (np.cumsum(same, axis=1) <= 3))[:, :, None], Z[q], np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)    # a band without ground stays NaN
            Z = np.nanmedian(Z, axis=1)
    near_k = max(1, int(math.ceil(p.crest_m / bw)))
    hits = {}
    for i in np.nonzero((Z <= pool - p.min_head_m).any(axis=1) & (Z[:, :near_k] >= pool - 0.1).any(axis=1))[0]:
        rt = _rim_toe(Z[i], near_k, bw, p.face_deg)
        if (rt is not None and pool - rt[1] >= p.min_head_m and rt[0] >= pool - 0.1
                and rt[0] - rt[1] >= 2.0 * p.min_head_m):
            hits[int(i)] = rt
    if not hits:
        return []
    keys = np.array(sorted(hits))
    # one stretch: hits up to 3 cells apart that look the same way (within 90 degrees) and have low ground between
    # their feet as well, so the two banks of a pond a few cells wide are not one, nor joined round its end.
    # Nodata on dry ground is left out, as in the shore profile; the pond's own water, off the grid, and high
    # ground end the stretch. Other water counts at its own height: a creek or pool at the toe, well below the
    # pool, is low ground, water near the pool level is not; without a height it ends the stretch. All are read
    # on the same nearest cell, so neighbouring water or a hole does not change a dry cell's height.
    pairs = cKDTree(np.column_stack([er[keys], ec[keys]])).query_pairs(3.0, p=np.inf, output_type="ndarray")
    a, b = keys[pairs[:, 0]], keys[pairs[:, 1]]
    link = vr[a] * vr[b] + vc[a] * vc[b] > 0.0
    foot = np.zeros(er.size)
    foot[keys] = [out[hits[i][3]] for i in keys]
    ends = water if void is None else water | void
    if other is not None:
        ends = ends | (other & ~np.isfinite(dem))
    for t in np.arange(1, 10) / 10.0:
        mr, mc = vr[a] * (1 - t) + vr[b] * t, vc[a] * (1 - t) + vc[b] * t
        far = (foot[a] * (1 - t) + foot[b] * t) / np.maximum(np.hypot(mr, mc), 1e-6)
        zr, zc = er[a] * (1 - t) + er[b] * t + mr * far, ec[a] * (1 - t) + ec[b] * t + mc * far
        rr, cc = np.rint(zr).astype(int), np.rint(zc).astype(int)
        inside = (rr >= 0) & (rr < dem.shape[0]) & (cc >= 0) & (cc < dem.shape[1])
        rr, cc = np.clip(rr, 0, dem.shape[0] - 1), np.clip(cc, 0, dem.shape[1] - 1)
        z = dem[rr, cc]
        link &= inside & ~ends[rr, cc] & (~np.isfinite(z) | (z <= pool - p.min_head_m))
    pairs = pairs[link]
    n, lab = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])),
                                             shape=(keys.size, keys.size)), directed=False)
    runs = []
    for k in range(n):
        ii = keys[lab == k]
        toe = min(hits[i][1] for i in ii)
        low = np.array([i for i in ii if hits[i][1] <= toe + 0.1])
        # breached in the middle of the lowest ground
        i = int(low[np.argmin(np.hypot(er[low] - er[low].mean(), ec[low] - ec[low].mean()))])
        b = np.arange(max(hits[i][2] - 1, 0), min(hits[i][2] + 2, nb))
        z = np.where(np.isfinite(dem[R[i, b], C[i, b]]), dem[R[i, b], C[i, b]], -np.inf)
        j = int(b[int(np.argmax(z))])
        # the top of each way out (a narrow crest is often between two bands): the lowest one spills
        rim = min(float(np.nanmax(Z[q, :hits[q][2] + 1])) for q in ii)
        runs.append({"rim": rim, "toe": toe, "head": pool - toe, "imp": True,
                     "k_rim": hits[i][2], "falling": any(hits[i][4] for i in ii),
                     "len_m": float((math.hypot(np.ptp(er[ii]), np.ptp(ec[ii])) + 1.0) * cell),
                     "breach": (int(R[i, j]), int(C[i, j])),
                     "az": (math.degrees(math.atan2(vc[i], -vr[i])) + 360.0) % 360.0})
    return sorted(runs, key=lambda d: -d["len_m"])


def analyze_pond(dem, water, cell, params=None, other=None, excavated_hint=False, dwr_dugout="",
                 pool_override=None):
    """Analyse one water body. `dem` (m, NaN = no data) and `water` (bool) share a grid whose cell
    is `cell` m; the window must reach `params.ring_m` beyond the water. `other` marks other water
    bodies (left out of the ground statistics). `excavated_hint`: the layer's own attribute says
    the water body is excavated (used only to tell a dugout from a natural depression).
    `dwr_dugout`: the DWR dugout structure_id this water body matches (core/dugouts.py); it is
    then classed a dugout whatever the LiDAR shape, so only the water above the natural ground
    (lowest rim over lowest toe, all sides) is released."""
    _need_scipy()
    p = params or PondParams()
    dem = np.asarray(dem, float).copy()
    dem[dem <= -9998.0] = np.nan
    void = np.asarray(water, bool) & ~np.isfinite(dem)
    water = np.asarray(water, bool) & np.isfinite(dem)
    if water.sum() < 4:
        raise ValueError("the water body covers fewer than 4 valid terrain cells at {:g} m".format(cell))
    other = None if other is None else (np.asarray(other, bool) & ~(water | void))
    notes = []

    if pool_override is not None and np.isfinite(pool_override):
        # a pool elevation measured straight from the classified LiDAR water surface (the class-9
        # water_elev mosaic), rather than inferred from the DEM / shoreline: the surface the water
        # class already found, so there is no flat-vs-shoreline guess.
        pool, pool_how, spread = float(pool_override), "measured LiDAR water surface (class-9 mosaic)", 0.0
        conf_low = False
    else:
        pool, pool_how, spread = estimate_pool(dem, water, p.flat_tol_m)
        conf_low = "shoreline" in pool_how
        if conf_low:
            notes.append("pool read from the shoreline (the DEM water surface is not flat, spread "
                         "{:.2f} m): +-0.3 m or more".format(spread))
    # a hole in the terrain inside the pond's own water is water at the pool level: cut out, it moved the shore away
    # from the dam and took its volume out. Where the terrain itself ends (a hole open to the window's edge), it stays out
    lab, _n = ndi.label(~np.isfinite(dem), np.ones((3, 3)))
    rim = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    fill = void & ~np.isin(lab, rim[rim > 0])
    dem[fill] = pool
    water, void = water | fill, void & ~fill
    if fill.any():
        notes.append("{:.0f} % of the water has no terrain height; taken as water at the pool level".format(
            max(1.0, 100.0 * fill.sum() / water.sum())))
    area = float(water.sum() * cell * cell)

    rws, cls = np.nonzero(water)
    centre = (float(rws.mean()), float(cls.mean()))
    prof = _profile(dem, water, other, cell, centre, p)
    Z, bw = prof["Z"], prof["bw"]
    near_k = max(1, int(math.ceil(p.crest_m / bw)))

    sec = []                                    # per sector: dict or None
    for s in range(N_SECTORS):
        rt = _rim_toe(Z[s], near_k, bw, p.face_deg)
        if rt is None:
            sec.append(None)
            continue
        rim, toe, k_rim, k_toe, falling = rt
        head = pool - toe
        sec.append({"s": s, "rim": rim, "toe": toe, "k_rim": k_rim, "k_toe": k_toe, "head": head,
                    "falling": falling,
                    "imp": bool(head >= p.min_head_m and rim >= pool - 0.1)})
    valid = [d for d in sec if d is not None]
    if len(valid) < N_SECTORS // 2:
        raise ValueError("terrain covers only {} of {} compass sectors around the water: the clip is "
                         "too small or has no data there".format(len(valid), N_SECTORS))
    if len(valid) < N_SECTORS:
        notes.append("{} of {} compass sectors have no terrain data".format(
            N_SECTORS - len(valid), N_SECTORS))
        conf_low = True
    imp = [d for d in valid if d["imp"]]
    arc = len(imp) * SECTOR_DEG

    bank = st.shore_slope_deg(dem, water, cell, ring_m=max(6.0, 3.0 * cell))
    shore = st.shore_slope_deg(dem, water, cell)
    if bank is None:
        bank = shore if shore is not None else 8.0
    if shore is None:
        shore = 8.0
        notes.append("shore slope defaulted to 8 deg")

    # a dam at the end of a long, narrow reservoir: a small arc from the middle, plain from its shore
    held = _shore_runs(dem, water, other, cell, pool, prof, p, void)
    held_ft = sum(d["len_m"] for d in held) / FT
    runs = [d for d in held if d["len_m"] >= max(p.min_run_m, 3.0 * cell)]
    if arc >= p.min_arc_deg:
        # the sectors decide, unless the valley sides hid most of the dam's height from them too
        deep = max([d["head"] for d in runs], default=0.0) > 1.5 * max([d["head"] for d in imp], default=0.0)
        held = runs = runs if deep else []

    if dwr_dugout:
        ptype, sel = T_DUGOUT, valid + held
        notes.append("dugout because DWR lists it (DWR dugout {})".format(dwr_dugout))
        if arc >= p.min_arc_deg:
            notes.append("the LiDAR shows {:.0f} deg of the shore holding water above the ground (an "
                         "embankment pond shape): kept a dugout as DWR lists it, released only above "
                         "the lowest natural ground - check an aerial image".format(arc))
        elif held:
            notes.append("the LiDAR shows {:.0f} ft of the shore holding water above the ground (a dam at the "
                         "end of a long, narrow reservoir?): kept a dugout as DWR lists it, released down to "
                         "the ground below that shore - check an aerial image".format(held_ft))
            conf_low = True
    elif arc >= p.min_arc_deg:
        ptype, sel = T_EMBANKMENT, runs or imp
        if runs:
            notes.append("a long, narrow reservoir: seen from the middle of the water the pool is {:.1f} ft above "
                         "the toe, straight out from the shore {:.1f} ft, which is used - check the dam on an "
                         "aerial image".format(max([d["head"] for d in imp], default=0.0) / FT,
                                               max(d["head"] for d in runs) / FT))
            conf_low = True
    elif runs:
        ptype, sel = T_EMBANKMENT, runs
        notes.append("{:.0f} ft of the shore holds water above the ground, but only {:.0f} deg seen from the "
                     "middle of the water: a dam at the end of a long, narrow reservoir, or a road or natural "
                     "bank beside lower ground - check an aerial image".format(
                         sum(d["len_m"] for d in runs) / FT, arc))
        conf_low = True
    else:
        if imp:
            notes.append("{:.0f} deg of the shore holds water above the ground, under the {:.0f} deg "
                         "needed for an embankment pond".format(arc, p.min_arc_deg))
        sel = valid + held
        if held:
            notes.append("{:.0f} ft of the shore holds water above the ground, in stretches too short for an "
                         "embankment pond - check an aerial image".format(held_ft))
            conf_low = True
        berm = sum(1 for d in valid if d["rim"] - d["toe"] >= p.min_head_m)
        why = []
        if excavated_hint:
            why.append("the layer says excavated")
        if bank >= p.dugout_slope_deg:
            why.append("steep banks ({:.0f} deg)".format(bank))
        if berm >= len(valid) / 2.0:
            why.append("a raised rim round the water")
        if why:
            ptype = T_DUGOUT
            notes.append("dugout because: " + ", ".join(why))
        else:
            ptype = T_DEPRESSION
    if ptype == T_EMBANKMENT and excavated_hint:
        notes.append("the layer says excavated, but the LiDAR shows water held above the ground "
                     "(spoil dike?)")

    crest_raw = min(d["rim"] for d in sel)
    ground = min(d["toe"] for d in sel)
    lead = min(sel, key=lambda d: d["toe"])
    if any(d["falling"] for d in sel if d["imp"]):
        notes.append("the embankment face is still falling steeply at {:.0f} m from the water: the toe "
                     "may be lower (raise the toe search distance)".format(p.ring_m))
        conf_low = True
    crest = max(crest_raw, pool + p.min_height_m)
    if crest_raw < pool + p.min_height_m:
        notes.append("crest {:.2f} m is under pool + {:.1f} m: set to pool + {:.1f} m".format(
            crest_raw - pool, p.min_height_m, p.min_height_m))
        if ptype == T_EMBANKMENT:
            conf_low = True

    # ---- storage (as tool 3) and the volume above the ground
    max_depth = p.max_depth_m
    depth = depth_proxy(water, cell, shore, max_depth, p.shape_factor)
    below = float(depth[water].sum() * cell * cell)
    top = max(crest, ground + 1e-6)
    steps_up = max(p.steps, 20)
    curve_up = st.above_pool_curve(dem, water, pool, top, cell, steps_up)
    ce = np.array([e for e, _ in curve_up]); cv = np.array([v for _, v in curve_up])
    bed = pool - depth[water]
    A = cell * cell

    def vol(z):
        if z >= pool:
            return below + float(np.interp(z, ce, cv))
        return float(np.maximum(z - bed, 0.0).sum() * A)

    above_pool = float(np.interp(crest, ce, cv))
    total = below + above_pool
    above_grade = max(0.0, vol(crest) - vol(ground)) if crest > ground else 0.0
    height = crest - ground
    # L07: when top == crest and steps_up == p.steps (the default, and every rim-ed pond that
    # actually produces a breach flood) this is the same point set as curve_up - reuse it instead
    # of a second above_pool_curve (ndi.label + np.isin per stage). The fallback keeps the exact
    # sample elevations in the degenerate crest == ground case (top = crest + 1e-6; no_flood then).
    if abs(top - crest) <= 1e-9 and steps_up == p.steps:
        curve = [(e, v + below) for e, v in curve_up]
    else:
        curve = [(e, v + below)
                 for e, v in st.above_pool_curve(dem, water, pool, crest, cell, p.steps)]

    no_flood, why_none = False, ""
    if height < p.min_height_m:
        no_flood = True
        why_none = ("the lowest rim is only {:.2f} ft above the natural ground: the water sits in a "
                    "hole and nothing stands above grade".format(max(height, 0.0) / FT))
    elif above_grade < p.release_min_m3:
        no_flood = True
        why_none = "{:.3f} ac-ft of water above the natural ground (limit {:g} ac-ft)".format(
            above_grade / AF_M3, p.release_min_m3 / AF_M3)

    # ---- breach point, direction, crest length
    breach_rc, az, crest_len = None, None, None
    if not no_flood:
        breach_rc, az = lead.get("breach"), lead.get("az")         # a stretch of shore has its own
        m = (prof["sect"] == lead.get("s", -1)) & (np.abs(prof["band"] - lead["k_rim"]) <= 1)
        if m.any():
            rr, cc = prof["rr"][m], prof["cc"][m]
            z = dem[rr, cc]
            j = int(np.argmax(z))
            breach_rc = (int(rr[j]), int(cc[j]))
            vx = cc - prof["ic"][rr, cc]
            vy = -(rr - prof["ir"][rr, cc])
            n = np.hypot(vx, vy)
            n[n == 0] = 1.0
            mx, my = float((vx / n).mean()), float((vy / n).mean())
            if abs(mx) + abs(my) > 1e-9:
                az = (math.degrees(math.atan2(mx, my)) + 360.0) % 360.0
        edge = water & ~ndi.binary_erosion(water)
        er, ec = np.nonzero(edge)
        es = sector_of(er, ec, *centre)
        use = {d["s"] for d in imp} if ptype == T_EMBANKMENT else {d["s"] for d in valid}
        crest_len = float(sum(1 for s in es if s in use) * cell)
        if ptype == T_EMBANKMENT and runs:
            crest_len = float(sum(d["len_m"] for d in runs))
        if ptype == T_EMBANKMENT and crest_len <= 0:
            crest_len = None

    if not no_flood and ptype == T_EMBANKMENT and crest - pool < 0.3:
        conf_low = True
    return PondResult(
        pond_type=ptype, pool_m=pool, pool_method=pool_how, crest_m=crest, ground_m=ground,
        height_m=height, head_m=pool - ground, freeboard_m=crest - pool, arc_deg=arc, area_m2=area,
        below_pool_m3=below, above_pool_m3=above_pool, total_m3=total, above_grade_m3=above_grade,
        max_depth_m=float(depth.max()), shore_slope_deg=shore, bank_slope_deg=bank,
        crest_len_m=crest_len, no_flood=no_flood, no_flood_reason=why_none, breach_rc=breach_rc,
        flow_az=az, confidence="low" if conf_low else "medium", notes=notes, curve=curve,
        sectors=[((d["s"] + 0.5) * SECTOR_DEG, d["rim"], d["toe"], d["head"], d["imp"])
                 for d in valid])


def type_counts(results):
    """{type: n, 'no breach flood': n} over an iterable of PondResult."""
    out = {}
    for r in results:
        out[r.pond_type] = out.get(r.pond_type, 0) + 1
        if r.no_flood:
            out["no breach flood"] = out.get("no breach flood", 0) + 1
    return out
