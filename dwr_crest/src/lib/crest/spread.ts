/**
 * Quasi-dynamic 2-D volume spread (the successor to the routed stage fill, PierreD, 2026-11-03).
 *
 * The routed stage fill (fill.ts) seeds the channel with a 1-D Manning stage and carries that surface across the
 * terrain. The 2026-11-03 fill review showed why that can't work: the carried surface runs down the valley with no
 * brake (neutral stability), so it lays down 40–5,000× the released water, and with that leak removed a 1-D stage
 * spread sideways under-covers a 2-D sheet. This module drops the stage altogether and pours VOLUME.
 *
 * The volume comes from the Muskingum-Cunge routing itself (routing.ts). For every stretch between two cut sections the
 * router integrates continuity, S(t) = ∫ (Q_in − Q_out) dt, and keeps the largest water volume the stretch ever holds
 * (storeMaxM3) and when. That is a distance-time slice of the flood: the water in that stretch at its own peak. Each
 * slice is poured as a level pool onto the terrain of its own stretch, so:
 *
 *   - it is volume-conserving slice by slice (the pool holds exactly the slice's volume),
 *   - the slices are wet at different times, so their sum is the flood's max-depth envelope volume, not one
 *     simultaneous pond of the release: Σ max_t S_j(t) → ∫ max_t A(x,t) dx as the stretches shrink. The envelope-to-
 *     release ratio (the LISFLOOD envelope holds ~3–5× the release on the baseline dams) comes out of the routing; it
 *     is not a tuned multiplier,
 *   - a slice can only occupy its own stretch's ground, so no water seeded near the dam can run down the valley over
 *     ground far below it (the leak that sank the stage fill).
 *
 * The stretch's ground is every cell whose nearest channel cell (4-neighbour distance from the traced centreline) lies
 * in that stretch, measured as height above that channel cell (HAND-like). The pool fills from the channel outward in
 * spill order (a priority flood on that height), so it backs into side lows only once it tops the saddle into them.
 *
 * Known under-prediction, stated rather than tuned away: a level pool reaches only ground below its level. A real
 * breach front carries momentum and surges over low divides it would not statically top, so the spread can miss
 * ground the front overruns (the opposite of the stage fill's leak; compare the Red River bathtub, which over-predicts).
 * It also depends on the traced channel being in the flood's valley; where the trace misses the flood (DWR-4031) the
 * pour lands in the wrong place.
 *
 * Velocity is Manning's on each wet cell, scaled per stretch so the stretch passes its routed peak discharge
 * (continuity) and capped at Froude 1; arrival is the routing's arrival at the stretch.
 *
 * Pure module (no DOM, no fetch). Metres, seconds, m³ inside.
 */

import { MaxHeap } from "./fill.ts";
import type { DemGrid } from "./outline.ts";
import { DEFAULT_ROUGHNESS, type RoughnessOptions, type RoutedSection } from "./routing.ts";
import type { Centerline } from "./sections.ts";

const M_PER_DEG_LAT = 110574;
const M_PER_DEG_LON_EQ = 111320;
const kxOf = (lat: number) => M_PER_DEG_LON_EQ * Math.cos((lat * Math.PI) / 180);
const NODATA = -9999;
const ACRE_M2 = 4046.8564224;
/** Tie-break slope (m/m) for the breach path on flat ground: far below any real bed slope (routing floor 1e-4). */
const FLAT_TIE = 1e-6;

export type SpreadOptions = {
  /** A cell counts as wet at this depth (m). Default 0.03 (~0.1 ft). */
  minDepthM?: number;
  /** How far from the channel (m) a cell can belong to a stretch. Default 3000. */
  maxLateralM?: number;
  /** Manning's n split for the velocity (the routing's default). */
  rough?: RoughnessOptions;
  /** The breach's released volume (m³), for the envelope-to-release ratio. */
  releasedM3?: number;
  /**
   * Treat each closed basin the traced channel enters as storage the wave must fill before it can pass (default true;
   * needs releasedM3). A basin that holds all the water still travelling ends the flood there as one level pool; a
   * smaller one fills to its spill level and the rest carries on. See spreadVolume.
   */
  basins?: boolean;
  /** A basin counts only when it is at least this deep below its spill level (m). Default BASIN_MIN_DEPTH_M. */
  basinMinDepthM?: number;
  /**
   * Ceiling on a pool's level above its stretch's channel bed once the stretch has run out of ground (m); the routed
   * flood passes 2× the dam's height. A pool the terrain contains is never cut by it. See spreadVolume step 4.
   */
  maxLevelM?: number;
  /**
   * Spread each stretch's slice along the channel over this window (m, centred) before pouring, keeping each run's
   * total; 0 pours each slice where the routing left it. Default SLICE_SMOOTH_M. See smoothSlices.
   */
  sliceSmoothM?: number;
};

/**
 * Window (m) the slices are smoothed over along the channel before the pour (PierreD, 2026-11-18: still patchy below
 * Sanford on Edenville). The routed stage on cut sections zig-zags from one section to the next (a narrows, then a
 * section topping its bank: 604, 622, 621, 610, 618, 606 ft within 2 km), so the slices did too, and each stretch's
 * pool stood high or low on its own wedge of ground: beads of deep water with dry gaps between. 300 m spans a few
 * sections and keeps the envelope following the routing down the valley; 1 km cost DWR-4031 (CSI 0.40 → 0.28).
 */
export const SLICE_SMOOTH_M = 300;

/**
 * Smooth slice volumes along the channel: each slice's volume per metre becomes the length-weighted mean of its
 * neighbours' within ±windowM/2, then each run is rescaled to its own total, so no water is made or lost. A run is a
 * stretch of consecutive slices not in a lake (`inPool`); lake stretches are left as they are (a lake is poured at its
 * own level). `x` are the section stations (n + 1 of them for n slices).
 */
export function smoothSlices(v: ArrayLike<number>, x: ArrayLike<number>, windowM: number, inPool: (j: number) => boolean = () => false): Float64Array {
  const n = v.length;
  const out = Float64Array.from(v);
  if (!(windowM > 0) || n < 2) return out;
  const half = windowM / 2;
  let a = 0;
  while (a < n) {
    if (inPool(a)) {
      a++;
      continue;
    }
    let b = a;
    while (b + 1 < n && !inPool(b + 1)) b++;
    const len = (j: number) => Math.max(1e-6, x[j + 1] - x[j]);
    const mid = (j: number) => 0.5 * (x[j] + x[j + 1]);
    let total = 0;
    let lo = a;
    let hi = a - 1;
    let sumV = 0;
    let sumL = 0;
    const sm = new Float64Array(b - a + 1);
    for (let j = a; j <= b; j++) {
      total += Math.max(0, v[j]);
      while (hi + 1 <= b && mid(hi + 1) <= mid(j) + half) {
        hi++;
        sumV += Math.max(0, v[hi]);
        sumL += len(hi);
      }
      while (lo < j && mid(lo) < mid(j) - half) {
        sumV -= Math.max(0, v[lo]);
        sumL -= len(lo);
        lo++;
      }
      sm[j - a] = sumL > 0 ? (sumV / sumL) * len(j) : Math.max(0, v[j]);
    }
    let smTotal = 0;
    for (const q of sm) smTotal += q;
    const f = smTotal > 0 ? total / smTotal : 0;
    for (let j = a; j <= b; j++) out[j] = sm[j - a] * f;
    a = b + 1;
  }
  return out;
}

/** Default for SpreadOptions.basinMinDepthM. */
export const BASIN_MIN_DEPTH_M = 1.0;

/**
 * How far above the routing's own stage a stretch that has run out of ground may still rise (m; 1 ft). The cap on an
 * exhausted stretch is the routed stage plus this, or the level that just reaches the stretch's last cell, whichever
 * is higher, and never above SpreadOptions.maxLevelM.
 */
export const EXHAUST_STAGE_ALLOWANCE_M = 0.3048;

export type SpreadResult = {
  width: number;
  height: number;
  /** Depth (m) per cell, 0 where dry. */
  depthM: Float32Array;
  /** Water surface (m) per cell, NaN where dry. */
  wseM: Float32Array;
  /** Velocity (m/s) per cell, NaN where dry. */
  velocityMps: Float32Array;
  /** Arrival (s from the breach start) per cell, NaN where dry. */
  arrivalS: Float32Array;
  wetCells: number;
  floodedAc: number;
  /** Water laid down (m³), counting only cells at or above minDepthM. */
  volumeM3: number;
  /** Σ of the slices poured (m³): the routing's envelope volume over the traced reach. */
  slicesM3: number;
  /** volumeM3 / releasedM3, when the release was given. */
  volumeRatio: number | null;
  /** Water left behind in depressions along the way (m³), taken out of the volume still travelling. */
  retainedM3: number;
  /** The volume still travelling past the last stretch poured (m³); 0 when the flood was all left behind. */
  travellingM3: number;
  /**
   * Stretches whose pool stood over every reachable cell: the ground ran out (at the lateral limit or the DEM's edge)
   * before the slice was poured.
   */
  exhaustedStretches: number;
  /**
   * Of those, the stretches whose pool was held at the cap (the routed stage + EXHAUST_STAGE_ALLOWANCE_M or the level
   * that just reaches the last cell, whichever is higher; never above maxLevelM) with part of the slice withheld.
   */
  cappedStretches: number;
  /** Σ of the slices laid on the ground (m³), every wet cell however thin: slicesM3 − unpouredM3. */
  pouredM3: number;
  /**
   * The part of the slices the cap withheld (m³): water the routing holds in a stretch whose reachable ground could
   * not take it without the pool standing deeper than the routed stage allows. It would stand beyond the DEM or the
   * lateral limit, not deeper on the cells shown. Before the cap it was stacked on them (277 ft on a 27.5 ft dam).
   */
  unpouredM3: number;
  /** Closed basins on the channel the wave filled to their spill level and passed. */
  basinsFilled: number;
  /**
   * Where the flood ended in a closed basin that holds all the water still travelling (the DEM has no way through it:
   * a road or rail fill with no culvert in the DEM, or a real basin); null when it never did.
   */
  stoppedIn: { atM: number; spillM: number; capacityM3: number; heldM3: number; areaAc: number } | null;
  stretches: number;
  reachedEdge: boolean;
  /**
   * The spread's ground: 1 on every cell some stretch could pour on (within maxLateralM of the channel, not behind the
   * dam). settlePools lets the water move only over this ground.
   */
  ground: Uint8Array;
  /**
   * 1 on the ground of every stretch held at the cap (cappedStretches): where its pool met the edge of its ground with
   * water still to pour. The layer marks the wet edge of that ground as where the flood goes on beyond the terrain.
   */
  held: Uint8Array;
  /**
   * How far down the channel the water got (m along the centreline, the downstream end of the last stretch with a wet
   * channel cell; 0 when none). The reach loop (reach.ts) reads it against the traced channel's end.
   */
  wetEndM: number;
};

/**
 * Pour each stretch's peak storage as a level pool on its own ground. `sections` must come from routeMuskingumCunge
 * (they carry storeMaxM3, peakCms, tArrivalS, slopeStage). Synchronous; spreadVolumeAsync is the same pour letting
 * the page breathe between its passes.
 */
export function spreadVolume(g: DemGrid, line: Centerline, sections: RoutedSection[], opts: SpreadOptions = {}): SpreadResult {
  const gen = spreadVolumeSteps(g, line, sections, opts);
  for (;;) {
    const r = gen.next();
    if (r.done) return r.value;
  }
}

/**
 * spreadVolume with a yield hook: the pour is one generator (spreadVolumeSteps) that pauses about every
 * BREATHE_CELLS cells of work, so the in-thread fallback (no Web Worker) can hand the event loop back the way the
 * outline's trace does. Same arithmetic in the same order, so the result is spreadVolume's, cell for cell.
 */
export async function spreadVolumeAsync(
  g: DemGrid,
  line: Centerline,
  sections: RoutedSection[],
  opts: SpreadOptions = {},
  yieldFn?: () => Promise<void>,
): Promise<SpreadResult> {
  const gen = spreadVolumeSteps(g, line, sections, opts);
  for (;;) {
    const r = gen.next();
    if (r.done) return r.value;
    if (yieldFn) await yieldFn();
  }
}

/** Cells of work between two pauses of the generator forms (about 10–30 ms of a pass on a laptop). */
export const BREATHE_CELLS = 150_000;

/** The pour, one pass at a time; see spreadVolume. */
function* spreadVolumeSteps(g: DemGrid, line: Centerline, sections: RoutedSection[], opts: SpreadOptions = {}): Generator<void, SpreadResult> {
  const W = g.width;
  const H = g.height;
  const N = W * H;
  const minDepth = opts.minDepthM ?? 0.03;
  const rough = opts.rough ?? DEFAULT_ROUGHNESS;
  const kx = kxOf(line.loc.lat);
  const dlon = (g.bbox[2] - g.bbox[0]) / W;
  const dlat = (g.bbox[3] - g.bbox[1]) / H;
  const cellMx = dlon * kx;
  const cellMy = dlat * M_PER_DEG_LAT;
  const cellM = Math.min(cellMx, cellMy);
  const cellM2 = cellMx * cellMy;
  const valid = (k: number) => {
    const z = g.z[k];
    return Number.isFinite(z) && z > NODATA + 1 && z < 9000;
  };
  const cellAt = (e: number, n: number) => {
    const lon = line.loc.lon + e / kx;
    const lat = line.loc.lat + n / M_PER_DEG_LAT;
    const i = Math.floor((lon - g.bbox[0]) / dlon);
    const j = Math.floor((g.bbox[3] - lat) / dlat);
    return i < 0 || j < 0 || i >= W || j >= H ? -1 : j * W + i;
  };
  const nS = sections.length;
  const stretchOf = (x: number) => {
    if (nS < 2 || x < sections[0].x || x >= sections[nS - 1].x) return -1;
    let lo = 0;
    let hi = nS - 1;
    while (hi - lo > 1) {
      const m = (lo + hi) >> 1;
      if (sections[m].x <= x) lo = m;
      else hi = m;
    }
    return lo;
  };

  // Downstream direction at the breach, so the reservoir side (behind the dam) is not handed to the first stretch.
  const p0 = line.pts[0];
  let pa = line.pts[line.pts.length - 1];
  for (const p of line.pts)
    if (p.x - p0.x >= 100) {
      pa = p;
      break;
    }
  const ul = Math.hypot(pa.e - p0.e, pa.n - p0.n) || 1;
  const u0: [number, number] = [(pa.e - p0.e) / ul, (pa.n - p0.n) / ul];
  const behindDam = (k: number) => {
    const i = k % W;
    const j = (k - i) / W;
    const e = (g.bbox[0] + (i + 0.5) * dlon - line.loc.lon) * kx - p0.e;
    const n = (g.bbox[3] - (j + 0.5) * dlat - line.loc.lat) * M_PER_DEG_LAT - p0.n;
    return e * u0[0] + n * u0[1] < 0;
  };

  // Lakes routed as level pools (routing.ts): every stretch of a lake is poured as one, at the lake's own level, so
  // the lake stands as one flat surface instead of a slice per stretch at levels of its own (Sanford Lake on
  // Edenville stood anywhere from 632 to 692 ft against the routed 639 ft). A lake's stretches take its first one's.
  const canon = new Int32Array(Math.max(1, nS));
  for (let j = 0; j < nS; j++) canon[j] = j > 0 && sections[j].pool != null && sections[j - 1].pool === sections[j].pool ? canon[j - 1] : j;
  const lakeLevel = (j: number) => (sections[j].pool != null && Number.isFinite(sections[j].wseM) ? sections[j].wseM : null);
  const slices = smoothSlices(
    sections.slice(0, Math.max(0, nS - 1)).map((q) => q.storeMaxM3),
    sections.map((q) => q.x),
    opts.sliceSmoothM ?? SLICE_SMOOTH_M,
    (j) => sections[j].pool != null,
  );

  // 1. Channel cells, each with its stretch.
  const label = new Int32Array(N).fill(-1);
  const bed = new Float64Array(N).fill(NaN);
  const dist = new Int32Array(N).fill(-1);
  const channel: number[] = [];
  for (let p = 0; p + 1 < line.pts.length; p++) {
    const a = line.pts[p];
    const b = line.pts[p + 1];
    const segM = Math.hypot(b.e - a.e, b.n - a.n);
    const steps = Math.max(1, Math.ceil(segM / (cellM * 0.5)));
    for (let s = 0; s <= steps; s++) {
      const f = s / steps;
      const k = cellAt(a.e + f * (b.e - a.e), a.n + f * (b.n - a.n));
      if (k < 0 || !valid(k) || dist[k] >= 0) continue;
      const j0 = stretchOf(a.x + f * (b.x - a.x));
      const j = j0 < 0 ? j0 : canon[j0];
      dist[k] = 0;
      label[k] = j;
      bed[k] = g.z[k];
      channel.push(k);
    }
  }

  // 2. Nearest channel cell: each cell joins the stretch of the channel cell nearest it in a straight line (up to
  // maxLateralM) and is measured against that cell's bed. Cells nearest the part of the trace past the last section
  // stay unlabelled. The nearest cell is found by handing each cell's nearest channel cell on to its neighbours, two
  // raster sweeps each way (a vector distance transform; exact to within about a cell).
  //
  // This used to be a 4-neighbour breadth-first search, i.e. nearest by grid steps (|Δi| + |Δj|). Under that measure a
  // point off a slanting channel is equally near a whole run of channel cells, and the search's queue order handed
  // whole grid columns (or rows) to one of them: wherever the channel ran on a slant, a stretch's ground became a strip
  // one or two cells wide reaching up to 3 km due north or south, across other drainages and up and down slopes, and
  // its level pool stood in whatever lows that strip crossed. On the flat DWR-2801 plain that drew the flood as a comb
  // of north-south stripes kilometres off the channel, deep where a stripe crossed a low and dry between (part of the
  // "deeper and narrower than LISFLOOD" of crest #63 §4).
  const maxD2 = (opts.maxLateralM ?? 3000) ** 2;
  {
    const seedOf = new Int32Array(N).fill(-1);
    const d2 = new Float64Array(N).fill(Infinity);
    for (const k of channel) {
      seedOf[k] = k;
      d2[k] = 0;
    }
    const take = (k: number, i: number, j: number) => {
      if (i < 0 || j < 0 || i >= W || j >= H) return;
      const sk = seedOf[j * W + i];
      if (sk < 0) return;
      const di = (k % W) - (sk % W);
      const dj = (k - (k % W)) / W - (sk - (sk % W)) / W;
      const d = (di * cellMx) ** 2 + (dj * cellMy) ** 2;
      if (d < d2[k]) {
        d2[k] = d;
        seedOf[k] = sk;
      }
    };
    const rowsPerBreath = Math.max(1, Math.floor(BREATHE_CELLS / (2 * W)));
    for (let sweep = 0; sweep < 2; sweep++) {
      for (let j = 0; j < H; j++) {
        for (let i = 0; i < W; i++) {
          const k = j * W + i;
          if (!valid(k)) continue;
          take(k, i - 1, j);
          take(k, i - 1, j - 1);
          take(k, i, j - 1);
          take(k, i + 1, j - 1);
        }
        for (let i = W - 1; i >= 0; i--) {
          const k = j * W + i;
          if (valid(k)) take(k, i + 1, j);
        }
        if (j % rowsPerBreath === rowsPerBreath - 1) yield;
      }
      for (let j = H - 1; j >= 0; j--) {
        for (let i = W - 1; i >= 0; i--) {
          const k = j * W + i;
          if (!valid(k)) continue;
          take(k, i + 1, j);
          take(k, i + 1, j + 1);
          take(k, i, j + 1);
          take(k, i - 1, j + 1);
        }
        for (let i = 0; i < W; i++) {
          const k = j * W + i;
          if (valid(k)) take(k, i - 1, j);
        }
        if (j % rowsPerBreath === rowsPerBreath - 1) yield;
      }
    }
    for (let k = 0; k < N; k++) {
      if (dist[k] === 0 || seedOf[k] < 0 || !valid(k) || d2[k] > maxD2) continue;
      const sk = seedOf[k];
      dist[k] = Math.max(1, Math.round(Math.sqrt(d2[k]) / cellM));
      label[k] = label[sk];
      bed[k] = bed[sk];
    }
  }
  for (let k = 0; k < N; k++) if (label[k] === 0 && dist[k] > 0 && behindDam(k)) label[k] = -1;

  // 3. Spill height: a priority flood from the channel on height above the reference bed, staying inside each
  // stretch, so a cell only becomes reachable once the pool tops every saddle between it and the channel.
  const spill = new Float64Array(N).fill(Infinity);
  const negKey = new Float64Array(N);
  const heap = new MaxHeap(negKey, Math.max(1024, channel.length * 4));
  for (const k of channel) {
    if (label[k] < 0) continue;
    spill[k] = 0;
    negKey[k] = 0;
    heap.push(k);
  }
  const done = new Uint8Array(N);
  const DI = [1, -1, 0, 0, 1, 1, -1, -1];
  const DJ = [0, 0, 1, -1, 1, -1, 1, -1];
  let popped = 0;
  while (heap.size > 0) {
    const c = heap.pop();
    if (done[c]) continue;
    done[c] = 1;
    if (++popped % BREATHE_CELLS === 0) yield;
    const ci = c % W;
    const cj = (c - ci) / W;
    for (let t = 0; t < 8; t++) {
      const i = ci + DI[t];
      const j = cj + DJ[t];
      if (i < 0 || j < 0 || i >= W || j >= H) continue;
      const m = j * W + i;
      if (done[m] || label[m] !== label[c]) continue;
      const s = Math.max(g.z[m] - bed[m], spill[c]);
      if (s < spill[m]) {
        spill[m] = s;
        negKey[m] = -s;
        heap.push(m);
      }
    }
  }

  // 3b. Depression storage: how deep each cell sits below the level it would have to rise to before draining off the
  // DEM (a priority flood from the DEM's edge). Water the pour leaves in a depression stays there after the wave has
  // passed, so it is taken out of the volume still travelling down the valley (below). The routing alone has no such
  // dead storage, which is why it carries a small flood the whole length of the reach.
  const pitDepth = new Float32Array(N);
  const lvl = new Float64Array(N).fill(NaN);
  if (opts.releasedM3 != null && opts.releasedM3 > 0) {
    const neg = new Float64Array(N);
    const h2 = new MaxHeap(neg, Math.max(1024, 2 * (W + H)));
    for (let k = 0; k < N; k++) {
      const i = k % W;
      const j = (k - i) / W;
      if (!valid(k)) continue;
      if (i === 0 || j === 0 || i === W - 1 || j === H - 1) {
        lvl[k] = g.z[k];
        neg[k] = -g.z[k];
        h2.push(k);
      }
    }
    popped = 0;
    while (h2.size > 0) {
      const c = h2.pop();
      if (++popped % BREATHE_CELLS === 0) yield;
      const ci = c % W;
      const cj = (c - ci) / W;
      for (let t = 0; t < 8; t++) {
        const i = ci + DI[t];
        const j = cj + DJ[t];
        if (i < 0 || j < 0 || i >= W || j >= H) continue;
        const m = j * W + i;
        if (!Number.isNaN(lvl[m]) || !valid(m)) continue;
        lvl[m] = Math.max(g.z[m], lvl[c]);
        neg[m] = -lvl[m];
        h2.push(m);
      }
    }
    for (let k = 0; k < N; k++) if (Number.isFinite(lvl[k])) pitDepth[k] = Math.max(0, lvl[k] - g.z[k]);
  }

  // 3c. Closed basins on the channel. A basin is a connected set of cells below one spill level (they share the
  // priority flood's level exactly). The routing has no idea a basin is there: on DWR-3034 a 22 ft road fill with no
  // culvert in the DEM closes a 233 ac-ft basin 1.7 km down, the LISFLOOD-FP run ponds the whole 71 ac-ft release
  // behind it, and the Muskingum-Cunge wave (which only sees the cut sections' thalwegs) runs on through it at
  // 4,000 cfs. Before the wave can pass a basin it has to fill it, so (below) each basin the channel enters takes its
  // capacity out of the water still travelling, and a basin that can hold all of that water ends the flood.
  const basinOf = new Int32Array(N).fill(-1);
  const basinCap: number[] = [];
  const basinStart: number[] = [];
  const basinCells: number[] = [];
  const basinAtStretch = new Map<number, number[]>();
  if ((opts.basins ?? true) && opts.releasedM3 != null && opts.releasedM3 > 0) {
    const PIT_EPS = 1e-3;
    const minBasin = opts.basinMinDepthM ?? BASIN_MIN_DEPTH_M;
    const stack: number[] = [];
    for (const k0 of channel) {
      if (label[k0] < 0 || basinOf[k0] !== -1 || !(pitDepth[k0] > PIT_EPS)) continue;
      const id = basinCap.length;
      basinStart.push(basinCells.length);
      let cap = 0;
      let deepest = 0;
      const from = basinCells.length;
      basinOf[k0] = id;
      stack.push(k0);
      while (stack.length) {
        const c = stack.pop()!;
        basinCells.push(c);
        cap += pitDepth[c] * cellM2;
        deepest = Math.max(deepest, pitDepth[c]);
        const ci = c % W;
        const cj = (c - ci) / W;
        for (let t = 0; t < 8; t++) {
          const i = ci + DI[t];
          const j = cj + DJ[t];
          if (i < 0 || j < 0 || i >= W || j >= H) continue;
          const m = j * W + i;
          if (basinOf[m] !== -1 || !(pitDepth[m] > PIT_EPS) || lvl[m] !== lvl[k0]) continue;
          basinOf[m] = id;
          stack.push(m);
        }
      }
      if (deepest < minBasin) {
        // Too shallow to matter as a barrier: its water is counted as before (dead storage under the slices).
        for (let r = from; r < basinCells.length; r++) basinOf[basinCells[r]] = -2;
        basinCells.length = from;
        basinStart.pop();
        continue;
      }
      // Lowest ground first, once here, so poolBasin (which can run twice for one basin) never sorts again.
      sortCellsBy(basinCells, from, basinCells.length, (k) => g.z[k]);
      basinCap.push(cap);
      // The basin acts at the first stretch whose channel enters it (channel cells are in trace order).
      const at = basinAtStretch.get(label[k0]) ?? [];
      at.push(id);
      basinAtStretch.set(label[k0], at);
    }
    basinStart.push(basinCells.length);
  }
  const basinHeld = new Float64Array(basinCap.length);

  // 4. Pour each stretch's slice: the level h (above the reference bed) at which the pool over the stretch's reachable
  // cells, taken in spill order, holds exactly the slice's volume.
  const counts = new Int32Array(nS + 1);
  for (let k = 0; k < N; k++) if (label[k] >= 0 && Number.isFinite(spill[k])) counts[label[k] + 1]++;
  for (let j = 0; j < nS; j++) counts[j + 1] += counts[j];
  const order = new Int32Array(counts[nS]);
  const fillPos = counts.slice();
  for (let k = 0; k < N; k++) if (label[k] >= 0 && Number.isFinite(spill[k])) order[fillPos[label[k]]++] = k;
  // One sort of the whole index, keyed (stretch, spill, height above bed): `order` is bucketed by stretch already
  // (a stable counting sort), so sorting each bucket in place by (spill, hand) gives the same order the per-stretch
  // `Array.from(subarray).sort(cmp)` gave, without a boxed copy and a comparator closure per stretch. Ties beyond
  // (spill, hand) keep raster order, as before (the stable sort over a raster-ordered bucket).
  yield;
  {
    const hand = new Float64Array(N);
    for (let k = 0; k < N; k++) hand[k] = g.z[k] - bed[k];
    const tmp = new Int32Array(order.length);
    for (let j = 0; j + 1 < nS; j++) {
      const a = counts[j];
      const b = counts[j + 1];
      if (b - a > 1) sortIndexRange(order, tmp, a, b, spill, hand);
      if ((b - a) > BREATHE_CELLS / 4) yield;
    }
  }
  yield;

  const depthM = new Float32Array(N);
  const wseOut = new Float32Array(N).fill(NaN);
  const velOut = new Float32Array(N).fill(NaN);
  const arrOut = new Float32Array(N).fill(NaN);
  let slicesM3 = 0;
  let pouredM3 = 0;
  let unpouredM3 = 0;
  let exhausted = 0;
  let capped = 0;
  let stretches = 0;
  let retainedM3 = 0;
  const v0 = opts.releasedM3 != null && opts.releasedM3 > 0 ? opts.releasedM3 : 0;
  let travelling = v0;
  let basinsFilled = 0;
  let stoppedIn: SpreadResult["stoppedIn"] = null;
  let poured = 0;
  const heldStretch = new Uint8Array(Math.max(1, nS));
  const sqrtOf = (s: number) => Math.sqrt(Math.max(s, 1e-6));
  // Lay a level pool holding `vol` (m³) over a basin's cells, lowest ground first (still water: velocity 0). The
  // basin's cells were sorted lowest first when the basin was found (step 3c).
  const poolBasin = (id: number, vol: number, tArr: number) => {
    const c0 = basinStart[id];
    const c1 = basinStart[id + 1];
    const target = vol / cellM2;
    let n = 0;
    let sumZ = 0;
    let h = lvl[basinCells[c0]];
    for (let r = c0; r < c1; r++) {
      n++;
      sumZ += g.z[basinCells[r]];
      const next = r + 1 < c1 ? g.z[basinCells[r + 1]] : Infinity;
      const hh = (target + sumZ) / n;
      if (hh <= next) {
        h = Math.min(hh, lvl[basinCells[c0]]);
        break;
      }
    }
    let area = 0;
    for (let r = c0; r < c0 + n; r++) {
      const k = basinCells[r];
      const d = h - g.z[k];
      if (d < minDepth) continue;
      area += cellM2;
      if (d > depthM[k]) {
        depthM[k] = d;
        wseOut[k] = h;
        velOut[k] = 0;
        arrOut[k] = Number.isFinite(arrOut[k]) ? Math.min(arrOut[k], tArr) : tArr;
      }
    }
    return { h, area };
  };
  for (let j = 0; j + 1 < nS; j++) {
    // Closed basins the channel enters in this stretch: the wave fills each before it can go on.
    let stop = false;
    for (const id of basinAtStretch.get(j) ?? []) {
      const room = basinCap[id] - basinHeld[id];
      if (!(room > 0)) continue;
      const tArr = sections[j].tArrivalS ?? sections[j].tPeakS;
      if (travelling <= room) {
        const held = basinHeld[id] + travelling;
        const { area } = poolBasin(id, held, tArr);
        retainedM3 += travelling;
        stoppedIn = { atM: sections[j].x, spillM: lvl[basinCells[basinStart[id]]], capacityM3: basinCap[id], heldM3: held, areaAc: area / ACRE_M2 };
        travelling = 0;
        stop = true;
        break;
      }
      poolBasin(id, basinCap[id], tArr);
      basinHeld[id] = basinCap[id];
      basinsFilled++;
      retainedM3 += room;
      travelling -= room;
    }
    if (stop) break;
    // The slice shrinks with the water already left behind in depressions upstream (the wave carries less).
    const lake = lakeLevel(j);
    let v = slices[j] * (v0 > 0 ? travelling / v0 : 1);
    const a = counts[j];
    const b = counts[j + 1];
    if (lake != null) {
      // The lake's stretches together, as one slice: whatever stands between the lake's peak level and the ground.
      let lv = 0;
      for (let r = a; r < b; r++) {
        const k = order[r];
        if (spill[k] + bed[k] <= lake) lv += Math.max(0, lake - g.z[k]);
      }
      v = lv * cellM2;
    }
    if (!(v > 0) || b <= a) continue;
    stretches++;
    slicesM3 += v;
    // Spill (connection) order, ties lowest ground first: every cell behind one saddle shares that saddle's spill
    // height, and the water that tops it runs to the lowest of them first. (Ties used to keep raster order.) The
    // stretch's bucket of `order` was sorted that way above; this is a view of it, not a copy.
    const cells = order.subarray(a, b);
    poured += cells.length;
    if (poured > BREATHE_CELLS) {
      poured = 0;
      yield;
    }
    const target = v / cellM2; // m of depth summed over cells
    // Pour the slice as a static fill-and-spill from the channel. With the cells of spill height ≤ L all standing at
    // level L, the pool holds F(L) = Σ (L − ground). F rises steadily between saddles and jumps at a saddle by the
    // room below it in the low behind (every cell behind a saddle shares the saddle's spill height, so they join as
    // one tie group). The slice's level is where F reaches it. When the slice runs out inside a jump, the pool stands
    // at the saddle on the near side and the rest runs into the low behind it, lowest ground first, as its own level
    // pool below the saddle. A slice too small to top a saddle is never laid across it (M13). (The earlier pour
    // perched that remainder over the tie group in raster order, north row first, and solved its level with every
    // member counted, so ground standing above the level was credited with negative depth and the water landed on
    // the low's northern cells rather than its lowest.)
    // When the pool has risen over every reachable cell (the stretch ran out of ground at the lateral limit or the
    // DEM's edge) the slice can no longer spread, only stack: without a cap the whole remainder went on as depth,
    // 277 ft on a 27.5 ft dam on DWR-2801, and the +3.5 ft bias against both LISFLOOD-FP and DSS-WISE. So an
    // exhausted pool is held at the routed stage + 1 ft or the level that just reaches its last cell, whichever is
    // higher, and never above maxLevelM (2× the dam height); the surplus is withheld and reported (unpouredM3). It is
    // water that would stand beyond the ground shown, not deeper on it.
    const levelOf = new Float64Array(cells.length).fill(NaN);
    const groundOf = (r: number) => g.z[cells[r]] - bed[cells[r]];
    const stageCap = (Number.isFinite(sections[j].stageM) ? sections[j].stageM : 0) + EXHAUST_STAGE_ALLOWANCE_M;
    let budget = target;
    let exhaustedHere = false;
    let cappedHere = false;
    if (lake != null) {
      for (let r = 0; r < cells.length; r++) if (spill[cells[r]] + bed[cells[r]] <= lake) levelOf[r] = lake - bed[cells[r]];
      budget = 0;
    } else {
      let cnt = 0;
      let sumG = 0;
      let r = 0;
      let settled = false;
      while (r < cells.length && !settled) {
        // The next tie group: every cell at this spill height.
        const S = spill[cells[r]];
        let e = r;
        let jump = 0;
        while (e < cells.length && spill[cells[e]] === S) {
          jump += S - groundOf(e);
          e++;
        }
        const fBefore = cnt * S - sumG; // what the pool holds standing at S before the group joins
        if (cnt > 0 && target <= fBefore) {
          // The level settles below this saddle.
          const L = (target + sumG) / cnt;
          for (let q = 0; q < r; q++) levelOf[q] = L;
          budget = 0;
          settled = true;
          break;
        }
        if (target <= fBefore + jump) {
          // Runs out inside the jump: the near side stands at S, the rest fills the group lowest ground first.
          for (let q = 0; q < r; q++) levelOf[q] = S;
          const rest = target - Math.max(0, fBefore);
          let n = 0;
          let sg = 0;
          let L = S;
          for (let q = r; q < e; q++) {
            n++;
            sg += groundOf(q);
            const nextG = q + 1 < e ? groundOf(q + 1) : S;
            const hh = (rest + sg) / n;
            if (hh <= nextG) {
              L = Math.min(hh, S);
              break;
            }
          }
          for (let q = r; q < r + n; q++) levelOf[q] = L;
          budget = 0;
          settled = true;
          break;
        }
        cnt += e - r;
        for (let q = r; q < e; q++) sumG += groundOf(q);
        r = e;
      }
      if (!settled && cnt > 0) {
        // The pool stood over every cell of the stretch: hold it at the cap and withhold the rest.
        exhaustedHere = true;
        const hh = (target + sumG) / cnt;
        let cap = Math.max(stageCap, spill[cells[cells.length - 1]]);
        if (opts.maxLevelM != null && opts.maxLevelM > 0) cap = Math.min(cap, opts.maxLevelM);
        let L = hh;
        let end = cells.length - 1;
        if (hh > cap + 1e-9) {
          L = cap;
          cappedHere = true;
          // Under a hard cap below the last cell's saddle, the cells it no longer reaches stay dry.
          while (end >= 0 && spill[cells[end]] > cap) end--;
        }
        let consumed = 0;
        for (let q = 0; q <= end; q++) {
          levelOf[q] = L;
          consumed += L - groundOf(q);
        }
        budget = target - consumed;
      }
    }
    pouredM3 += Math.max(0, target - budget) * cellM2;
    if (exhaustedHere) exhausted++;
    if (cappedHere) {
      heldStretch[j] = 1;
      capped++;
      unpouredM3 += Math.max(0, budget) * cellM2;
    }
    // Velocity: Manning on each wet cell, then one factor so the stretch passes its routed peak (Σ v·d·w = Qpeak,
    // with each cell's width across the flow its area over the stretch length).
    let jEnd = j;
    while (jEnd + 2 < nS && canon[jEnd + 1] === j) jEnd++;
    const dx = Math.max(cellM, sections[jEnd + 1].x - sections[j].x);
    const sS = sqrtOf(sections[j].slopeStage);
    let qMan = 0;
    for (let r = 0; r < cells.length; r++) {
      const level = levelOf[r];
      if (!Number.isFinite(level)) continue;
      const k = cells[r];
      const d = bed[k] + level - g.z[k];
      if (d < minDepth) continue;
      const nn = d <= rough.bankfullM ? rough.nChannel : rough.nFloodplain;
      qMan += (Math.pow(d, 5 / 3) * sS * cellM2) / (nn * dx);
    }
    const scale = qMan > 0 ? sections[j].peakCms / qMan : 0;
    const tArr = sections[j].tArrivalS ?? sections[j].tPeakS;
    let dead = 0;
    for (let r = 0; r < cells.length; r++) {
      const level = levelOf[r];
      if (!Number.isFinite(level)) continue;
      const k = cells[r];
      const d = bed[k] + level - g.z[k];
      if (d < minDepth) continue;
      // A basin the wave already filled keeps its (deeper) standing pool.
      if (basinOf[k] >= 0 && depthM[k] > d) continue;
      depthM[k] = d;
      const kept = Math.min(d, pitDepth[k]) * cellM2;
      const bid = basinOf[k];
      if (bid >= 0) {
        // Water already standing in a basin counts against its room, once.
        const add = Math.min(kept, Math.max(0, basinCap[bid] - basinHeld[bid]));
        basinHeld[bid] += add;
        dead += add;
      } else dead += kept;
      wseOut[k] = bed[k] + level;
      const nn = d <= rough.bankfullM ? rough.nChannel : rough.nFloodplain;
      // Froude ≤ 1: a pool too thin for the stretch's peak would otherwise need impossible speeds to pass it.
      velOut[k] = Math.min((scale * Math.pow(d, 2 / 3) * sS) / nn, Math.sqrt(9.80665 * d));
      arrOut[k] = tArr;
    }
    retainedM3 += dead;
    if (v0 > 0) {
      travelling = Math.max(0, travelling - dead);
      if (travelling <= 0) break;
    }
  }

  let wetCells = 0;
  let volumeM3 = 0;
  let reachedEdge = false;
  let lastWet = -1;
  for (const k of channel) if (depthM[k] > 0 && label[k] > lastWet) lastWet = label[k];
  const wetEndM = lastWet >= 0 ? sections[Math.min(lastWet + 1, nS - 1)].x : 0;
  for (let k = 0; k < N; k++) {
    if (depthM[k] <= 0) continue;
    wetCells++;
    volumeM3 += depthM[k] * cellM2;
    const i = k % W;
    const j = (k - i) / W;
    if (i === 0 || j === 0 || i === W - 1 || j === H - 1) reachedEdge = true;
  }
  const rel = opts.releasedM3;
  const ground = new Uint8Array(N);
  for (let k = 0; k < N; k++) if (label[k] >= 0 && valid(k)) ground[k] = 1;
  const held = new Uint8Array(N);
  for (let k = 0; k < N; k++) if (ground[k] && heldStretch[label[k]]) held[k] = 1;
  return {
    width: W,
    height: H,
    depthM,
    wseM: wseOut,
    velocityMps: velOut,
    arrivalS: arrOut,
    wetCells,
    floodedAc: (wetCells * cellM2) / ACRE_M2,
    volumeM3,
    slicesM3,
    volumeRatio: rel && rel > 0 ? volumeM3 / rel : null,
    retainedM3,
    travellingM3: travelling,
    exhaustedStretches: exhausted,
    cappedStretches: capped,
    pouredM3,
    unpouredM3,
    basinsFilled,
    stoppedIn,
    stretches,
    reachedEdge,
    ground,
    held,
    wetEndM,
  };
}

/** Default sweeps of settlePools on the desk's routed flood. */
export const SETTLE_SWEEPS = 100;
/** Fraction of the surface difference that crosses an edge in one sweep (≤ 0.25 keeps the explicit relaxation stable). */
const SETTLE_RATE = 0.2;
/**
 * settlePools stops early once the largest transfer across any one edge in a sweep is under this fraction of the wet
 * threshold (minDepth, in the layer's unit: 0.1 ft on the desk → 1e-4 ft a sweep). Water still moving that little
 * cannot change a cell's band or wet state within the remaining sweeps (at most SETTLE_SWEEPS × 1e-4 ft = 0.01 ft),
 * so the surface is taken as settled. The sweeps actually run are reported (SettleOutcome.sweepsRun).
 */
export const SETTLE_TOL_FRACTION = 1e-3;

export type SettleOutcome = {
  wetCells: number;
  /** Σ depth over the wet cells (layer unit × cells). */
  volume: number;
  /** Sweeps actually run: `sweeps`, or fewer when the surface settled early (SETTLE_TOL_FRACTION). */
  sweepsRun: number;
};

export type SettleLayer = {
  /** Depth per cell (0 where dry), in the layer's own length unit; changed in place. */
  depth: Float32Array;
  /** Velocity and arrival per cell (NaN where dry); a newly wet cell takes them from the pool that reached it. */
  velocity?: Float32Array;
  arrival?: Float32Array;
};

/**
 * Let the poured pools find one water surface (PierreD, 2026-11-05: the routed flood looked "patchy").
 *
 * Each stretch of the spread is about one routing step long (tens of metres) while its ground reaches up to
 * maxLateralM sideways, so on a plain or round a bend its ground is a long thin wedge fanning out from the channel, and
 * each slice stands at its own level on its own wedge. Next to a pool at one level lies the next stretch's dry wedge:
 * lower ground the water never reached only because it belonged to another stretch. On the DWR-2801 plain that drew
 * the flood as a fan of wet and dry wedges.
 *
 * This lets the poured water run for `sweeps` sweeps of a conservative level relaxation: across every 4-neighbour edge
 * between two cells of `ground`, water moves from the higher surface to the lower, SETTLE_RATE of the difference, and
 * never more than the giver holds above the wet threshold, so no film creeps out of a pool and no cell goes below zero.
 * Water is only moved, never made or lost (Σ depth is conserved to rounding, less the films under `minDepth` dropped at
 * the end), and it moves at most a cell per sweep, so pools join where they stood side by side while the water stays
 * where the routing put it down the valley. Works in any length unit; `minDepth` and `gravity` must be in it.
 */
export async function settlePools(
  g: DemGrid,
  ground: Uint8Array,
  layer: SettleLayer,
  opts: { sweeps: number; minDepth: number; zScale?: number; gravity?: number; yieldFn?: () => Promise<void>; tolerance?: number },
): Promise<SettleOutcome> {
  const W = g.width;
  const H = g.height;
  const N = W * H;
  const sweeps = Math.max(0, Math.floor(opts.sweeps));
  const minDepth = opts.minDepth;
  const zs = opts.zScale ?? 1;
  // Early exit (see SETTLE_TOL_FRACTION): a sweep whose largest edge transfer is under this ends the relaxation.
  const tol = opts.tolerance ?? SETTLE_TOL_FRACTION * minDepth;
  const out = layer.depth;
  let i0 = W;
  let i1 = -1;
  let j0 = H;
  let j1 = -1;
  for (let k = 0; k < N; k++) {
    if (!(out[k] > 0)) continue;
    const i = k % W;
    const j = (k - i) / W;
    if (i < i0) i0 = i;
    if (i > i1) i1 = i;
    if (j < j0) j0 = j;
    if (j > j1) j1 = j;
  }
  if (i1 < 0 || sweeps === 0) {
    let wetCells = 0;
    let volume = 0;
    for (let k = 0; k < N; k++)
      if (out[k] > 0) {
        wetCells++;
        volume += out[k];
      }
    return { wetCells, volume, sweepsRun: 0 };
  }
  i0 = Math.max(0, i0 - sweeps);
  i1 = Math.min(W - 1, i1 + sweeps);
  j0 = Math.max(0, j0 - sweeps);
  j1 = Math.min(H - 1, j1 + sweeps);
  const z = new Float64Array(N);
  const d = new Float64Array(N);
  for (let k = 0; k < N; k++) {
    z[k] = g.z[k] * zs;
    d[k] = out[k] > 0 ? out[k] : 0;
  }
  const delta = new Float64Array(N);
  const from = new Int32Array(N).fill(-1);
  const R = SETTLE_RATE;
  // The wet span of each row (first and last column holding water, or that water was handed to). Two dry cells move
  // nothing, so a sweep need only visit the cells that are wet or have a wet east / south neighbour: the span, one
  // cell out, and the row above a wet row. Water moves at most a cell a sweep and the spans grow with every hand-over,
  // so they stay a superset of the wet cells; the cells skipped are exactly the ones the full scan skipped by its own
  // dry-dry test, so the arithmetic (and its order) is unchanged. On a 1,000 × 1,000 terrain the wet area is a tenth
  // of the box or less, so a sweep costs a tenth of what the full-box scan did.
  const lo = new Int32Array(H).fill(W);
  const hi = new Int32Array(H).fill(-1);
  let jLo = H;
  let jHi = -1;
  for (let j = j0; j <= j1; j++)
    for (let i = i0; i <= i1; i++)
      if (d[j * W + i] > 0) {
        if (i < lo[j]) lo[j] = i;
        if (i > hi[j]) hi[j] = i;
        if (j < jLo) jLo = j;
        if (j > jHi) jHi = j;
      }
  const applyRow = (j: number) => {
    if (hi[j] < 0) return;
    for (let k = j * W + lo[j], e = j * W + hi[j]; k <= e; k++) {
      if (delta[k] === 0) continue;
      d[k] = Math.max(0, d[k] + delta[k]);
      delta[k] = 0;
    }
  };
  let sweepsRun = 0;
  for (let s = 0; s < sweeps; s++) {
    let maxQ = 0;
    const jFrom = Math.max(j0, jLo - 1);
    const jTo = Math.min(j1, jHi);
    for (let j = jFrom; j <= jTo; j++) {
      const row = j * W;
      const below = j < j1 ? j + 1 : -1;
      const iFrom = Math.max(i0, Math.min(lo[j] - 1, below >= 0 ? lo[below] : W));
      const iTo = Math.min(i1, Math.max(hi[j], below >= 0 ? hi[below] : -1));
      for (let i = iFrom; i <= iTo; i++) {
        const a = row + i;
        if (!ground[a]) continue;
        const da = d[a];
        // Each edge once, to the east and to the south. Most of the box is dry: two dry cells move nothing.
        for (let t = 0; t < 2; t++) {
          if (t === 0 ? i >= i1 : j >= j1) continue;
          const b = t === 0 ? a + 1 : a + W;
          const db = d[b];
          if (!ground[b] || (da <= 0 && db <= 0)) continue;
          const diff = z[a] + da - (z[b] + db);
          if (diff > 0) {
            const q = R * Math.min(diff, da - minDepth);
            if (q > 0) {
              delta[a] -= q;
              delta[b] += q;
              if (q > maxQ) maxQ = q;
              if (from[b] < 0 && !(db > 0)) from[b] = a;
              // b joins its row's span (east: this row, column i + 1; south: the row below, column i).
              if (t === 0) {
                if (i + 1 > hi[j]) hi[j] = i + 1;
              } else {
                if (i < lo[j + 1]) lo[j + 1] = i;
                if (i > hi[j + 1]) hi[j + 1] = i;
                if (j + 1 > jHi) jHi = j + 1;
              }
            }
          } else if (diff < 0) {
            const q = R * Math.min(-diff, db - minDepth);
            if (q > 0) {
              delta[b] -= q;
              delta[a] += q;
              if (q > maxQ) maxQ = q;
              if (from[a] < 0 && !(da > 0)) from[a] = b;
              if (i < lo[j]) lo[j] = i;
              if (i > hi[j]) hi[j] = i;
              if (j < jLo) jLo = j;
            }
          }
        }
      }
      // Row j-1 has had all its edges: apply its change now (the sweep reads the depths as they stood).
      if (j > jFrom) applyRow(j - 1);
    }
    if (jTo >= jFrom) {
      applyRow(jTo);
      // The last row's south edges may have handed water to the row below it.
      if (jTo + 1 <= j1) applyRow(jTo + 1);
    }
    sweepsRun++;
    // Settled: nothing moved more than the tolerance anywhere this sweep, so the rest would move less still.
    if (maxQ < tol) break;
    if (opts.yieldFn && s % 10 === 9) await opts.yieldFn();
  }
  // A newly wet cell takes the arrival and velocity of the pool that first reached it (chains are followed back).
  const vel = layer.velocity;
  const arr = layer.arrival;
  if (vel || arr) {
    for (let pass = 0; pass <= sweeps; pass++) {
      let more = false;
      for (let j = j0; j <= j1; j++)
        for (let i = i0; i <= i1; i++) {
          const k = j * W + i;
          const f = from[k];
          if (f < 0 || out[k] > 0) continue;
          const src = arr ? arr[f] : vel![f];
          if (!Number.isFinite(src)) {
            more = true;
            continue;
          }
          if (arr) arr[k] = arr[f];
          if (vel) vel[k] = vel[f];
          out[k] = -1; // reached: mark so the chain moves on (cleared below)
        }
      if (!more) break;
    }
  }
  const gr = opts.gravity ?? 9.80665;
  let wetCells = 0;
  let volume = 0;
  for (let j = j0; j <= j1; j++)
    for (let i = i0; i <= i1; i++) {
      const k = j * W + i;
      const dk = d[k] >= minDepth ? d[k] : 0;
      out[k] = dk;
      if (dk > 0) {
        wetCells++;
        volume += dk;
        if (vel) vel[k] = Math.min(Number.isFinite(vel[k]) ? vel[k] : 0, Math.sqrt(gr * dk));
      } else {
        if (vel) vel[k] = NaN;
        if (arr) arr[k] = NaN;
      }
    }
  return { wetCells, volume, sweepsRun };
}

/**
 * The breach's own flow path, for the spread: where water let go just below the breach actually goes on this DEM.
 * A lowest-first exploration from the toe (each step takes the lowest unvisited ground next to the water so far), so
 * the path runs down the valley floor, fills any closed basin on the way up to its spill point and carries on over the
 * saddle, until it reaches the DEM's border. Cells behind the dam (upstream of it along the desk bearing `u`) are
 * walls, so the path can't run back through the breach into the reservoir.
 *
 * Unlike the outline's drainage trace (which follows the drainage TO the nearest domain edge, and so can leave by a
 * side of the domain close to the dam, or the wrong way out of a prairie pothole), this follows the water FROM the
 * breach. Returns null when it never leaves the start cell.
 */
export function breachPath(
  g: DemGrid,
  loc: { lon: number; lat: number },
  u: [number, number],
  start: { e: number; n: number },
  opts: { maxCells?: number; startSearchM?: number; farEndFraction?: number; simplifyM?: number } = {},
): Centerline | null {
  const W = g.width;
  const H = g.height;
  const N = W * H;
  const kx = kxOf(loc.lat);
  const dlon = (g.bbox[2] - g.bbox[0]) / W;
  const dlat = (g.bbox[3] - g.bbox[1]) / H;
  const eOf = (i: number) => (g.bbox[0] + (i + 0.5) * dlon - loc.lon) * kx;
  const nOf = (j: number) => (g.bbox[3] - (j + 0.5) * dlat - loc.lat) * M_PER_DEG_LAT;
  const valid = (k: number) => {
    const z = g.z[k];
    return Number.isFinite(z) && z > NODATA + 1 && z < 9000;
  };
  const i0 = Math.floor((loc.lon + start.e / kx - g.bbox[0]) / dlon);
  const j0 = Math.floor((g.bbox[3] - (loc.lat + start.n / M_PER_DEG_LAT)) / dlat);
  if (i0 < 0 || j0 < 0 || i0 >= W || j0 >= H) return null;
  let k0 = j0 * W + i0;
  // Start where the Runner puts its inflow: the lowest ground within startSearchM of the dam on the downstream side
  // (the toe of the breach), not wherever the bearing happens to land 60 m out, which can sit on the embankment's
  // flank and send the path off sideways.
  const rS = opts.startSearchM ?? 105;
  if (rS > 0) {
    let best = valid(k0) ? g.z[k0] : Infinity;
    const ri = Math.ceil(rS / (dlon * kx)) + 1;
    const rj = Math.ceil(rS / (dlat * M_PER_DEG_LAT)) + 1;
    const ic = Math.floor((loc.lon - g.bbox[0]) / dlon);
    const jc = Math.floor((g.bbox[3] - loc.lat) / dlat);
    for (let j = Math.max(0, jc - rj); j <= Math.min(H - 1, jc + rj); j++)
      for (let i = Math.max(0, ic - ri); i <= Math.min(W - 1, ic + ri); i++) {
        const k = j * W + i;
        const e = eOf(i);
        const n = nOf(j);
        if (!valid(k) || Math.hypot(e, n) > rS || e * u[0] + n * u[1] < 0) continue;
        if (g.z[k] < best) {
          best = g.z[k];
          k0 = k;
        }
      }
  }
  if (!valid(k0)) return null;
  let maxAlong = 0;
  for (let j = 0; j < H; j += 4) for (let i = 0; i < W; i += 4) maxAlong = Math.max(maxAlong, eOf(i) * u[0] + nOf(j) * u[1]);
  const farEnd = (opts.farEndFraction ?? 0.6) * maxAlong;
  const parent = new Int32Array(N).fill(-1);
  const pathM = new Float64Array(N);
  const cellD = Math.min(dlon * kx, dlat * M_PER_DEG_LAT);
  const seen = new Uint8Array(N);
  const neg = new Float64Array(N);
  const heap = new MaxHeap(neg, 4096);
  seen[k0] = 1;
  neg[k0] = -g.z[k0];
  heap.push(k0);
  const DI = [1, -1, 0, 0, 1, 1, -1, -1];
  const DJ = [0, 0, 1, -1, 1, -1, 1, -1];
  const maxCells = opts.maxCells ?? N;
  let popped = 0;
  let end = -1;
  // If the far end is never reached (a closed basin holds everything), end at the farthest cell the water got to.
  let lastFar = -1;
  let farA = -Infinity;
  while (heap.size > 0 && popped++ < maxCells) {
    const c = heap.pop();
    {
      const a = eOf(c % W) * u[0] + nOf((c - (c % W)) / W) * u[1];
      if (a > farA) {
        farA = a;
        lastFar = c;
      }
    }
    const ci = c % W;
    const cj = (c - ci) / W;
    // The DEM is a corridor along the bearing: its far end is the way out. Its sides are only where the corridor was
    // cut (a pond the box clips would otherwise "drain" sideways at its own level), so they don't end the path.
    if ((ci === 0 || cj === 0 || ci === W - 1 || cj === H - 1) && eOf(ci) * u[0] + nOf(cj) * u[1] >= farEnd) {
      end = c;
      break;
    }
    for (let t = 0; t < 8; t++) {
      const i = ci + DI[t];
      const j = cj + DJ[t];
      if (i < 0 || j < 0 || i >= W || j >= H) continue;
      const m = j * W + i;
      if (seen[m] || !valid(m)) continue;
      seen[m] = 1;
      if (eOf(i) * u[0] + nOf(j) * u[1] < 0) continue; // behind the dam
      parent[m] = c;
      // Ties on flat ground (a hydro-flattened pond, a level field) go to the cell nearer the start along the path, so
      // the path crosses a flat straight instead of zig-zagging through it in arbitrary heap order.
      pathM[m] = pathM[c] + (DI[t] !== 0 && DJ[t] !== 0 ? cellD * Math.SQRT2 : cellD);
      neg[m] = -(g.z[m] + FLAT_TIE * pathM[m]);
      heap.push(m);
    }
  }
  if (end < 0) end = lastFar;
  if (end < 0) return null;
  const chain: number[] = [];
  for (let k = end; k >= 0; k = parent[k]) chain.push(k);
  chain.reverse();
  if (chain.length < 2) return null;
  // Simplify (Douglas-Peucker): through potholes and flats the lowest-first walk detours to each low and back, which
  // would lengthen the reach (and so the routed storage) without moving the water any further down the valley. The
  // simplified line keeps every turn larger than simplifyM; sections are cut along it and resampled evenly anyway.
  // Off by default: on the baseline it shortened the reaches without bringing the envelope ratio into band.
  const raw = chain.map((k) => {
    const i = k % W;
    return { e: eOf(i), n: nOf((k - i) / W) };
  });
  const keep = douglasPeucker(raw, opts.simplifyM ?? 0);
  const pts: { e: number; n: number; x: number }[] = [];
  let x = 0;
  for (let p = 0; p < keep.length; p++) {
    const { e, n } = keep[p];
    if (p > 0) x += Math.hypot(e - pts[p - 1].e, n - pts[p - 1].n);
    pts.push({ e, n, x });
  }
  return { loc: { lon: loc.lon, lat: loc.lat }, pts };
}

/**
 * Sort cells[from, to) in place by key(k), ascending, stable. A merge sort on a typed scratch: the Array sort it
 * replaces boxed every index and called a closure per comparison.
 */
export function sortCellsBy(cells: number[], from: number, to: number, key: (k: number) => number): void {
  const n = to - from;
  if (n < 2) return;
  const idx = new Int32Array(n);
  for (let r = 0; r < n; r++) idx[r] = cells[from + r];
  const keys = new Float64Array(n);
  for (let r = 0; r < n; r++) keys[r] = key(idx[r]);
  const ord = new Int32Array(n);
  for (let r = 0; r < n; r++) ord[r] = r;
  const tmp = new Int32Array(n);
  mergeSortIdx(ord, tmp, 0, n, (p, q) => keys[p] - keys[q]);
  for (let r = 0; r < n; r++) cells[from + r] = idx[ord[r]];
}

/**
 * Sort order[a, b) in place by (primary[k], secondary[k]), ascending, stable (ties keep their order). `tmp` is scratch
 * at least as long as `order`. Typed-array merge sort: no boxing, no closure per element, the same order the
 * `Array.from(...).sort((p, q) => primary[p] - primary[q] || secondary[p] - secondary[q])` it replaces gave.
 */
export function sortIndexRange(order: Int32Array, tmp: Int32Array, a: number, b: number, primary: ArrayLike<number>, secondary: ArrayLike<number>): void {
  if (b - a < 2) return;
  const cmp = (p: number, q: number) => {
    const d = primary[p] - primary[q];
    // Infinity - Infinity is NaN; cells with an infinite spill never reach `order`, but keep the sort total anyway.
    if (d !== 0 && d === d) return d;
    return secondary[p] - secondary[q];
  };
  mergeSortIdx(order, tmp, a, b, cmp);
}

/** Stable bottom-up merge sort of arr[a, b) with `tmp` as scratch (same length as arr). */
function mergeSortIdx(arr: Int32Array, tmp: Int32Array, a: number, b: number, cmp: (p: number, q: number) => number): void {
  const n = b - a;
  // Insertion sort for the short runs, then merge them: fast on the small stretches, O(n log n) on the big ones.
  const RUN = 24;
  for (let s = a; s < b; s += RUN) {
    const e = Math.min(b, s + RUN);
    for (let i = s + 1; i < e; i++) {
      const v = arr[i];
      let j = i - 1;
      while (j >= s && cmp(arr[j], v) > 0) {
        arr[j + 1] = arr[j];
        j--;
      }
      arr[j + 1] = v;
    }
  }
  if (n <= RUN) return;
  let src = arr;
  let dst = tmp;
  for (let width = RUN; width < n; width *= 2) {
    for (let s = a; s < b; s += 2 * width) {
      const mid = Math.min(b, s + width);
      const e = Math.min(b, s + 2 * width);
      let i = s;
      let j = mid;
      let o = s;
      while (i < mid && j < e) dst[o++] = cmp(src[j], src[i]) < 0 ? src[j++] : src[i++];
      while (i < mid) dst[o++] = src[i++];
      while (j < e) dst[o++] = src[j++];
    }
    const t = src;
    src = dst;
    dst = t;
  }
  if (src !== arr) for (let i = a; i < b; i++) arr[i] = src[i];
}

/** Douglas-Peucker simplification of a polyline (iterative), keeping the end points. */
function douglasPeucker(p: { e: number; n: number }[], tol: number): { e: number; n: number }[] {
  if (p.length < 3 || !(tol > 0)) return p.slice();
  const keep = new Uint8Array(p.length);
  keep[0] = keep[p.length - 1] = 1;
  const stack: [number, number][] = [[0, p.length - 1]];
  while (stack.length) {
    const [a, b] = stack.pop()!;
    const ax = p[a].e;
    const ay = p[a].n;
    const dx = p[b].e - ax;
    const dy = p[b].n - ay;
    const L = Math.hypot(dx, dy);
    let best = -1;
    let bd = tol;
    for (let i = a + 1; i < b; i++) {
      const d = L > 0 ? Math.abs((p[i].e - ax) * dy - (p[i].n - ay) * dx) / L : Math.hypot(p[i].e - ax, p[i].n - ay);
      if (d > bd) {
        bd = d;
        best = i;
      }
    }
    if (best >= 0) {
      keep[best] = 1;
      stack.push([a, best], [best, b]);
    }
  }
  return p.filter((_, i) => keep[i]);
}
