import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { analyze } from "./engine.ts";
import { channelDistances, type DemGrid, outlineInputs } from "./outline.ts";
import { buildRoutedFlood } from "./routed-flood.ts";
import { SAMPLE_DAMS } from "./samples.ts";

// The sections and the routing measure distance along the traced channel, whichever way the valley turns. It used to be
// the farthest distance reached along the dam's bearing, which stands still while a valley runs sideways: no sections
// were cut there, no water was poured, and the flood reached the ground below the bend early.

const ND = SAMPLE_DAMS.find((d) => d.nid === "ND00199")!;
const RESULT = analyze(ND);
const io = outlineInputs(ND, RESULT);
if (!io.ok) throw new Error(io.reason);
const INPUTS = io.inputs;
const LOC = INPUTS.loc;
const KX = 111320 * Math.cos((LOC.lat * Math.PI) / 180);
const KY = 110574;
const BED0 = (RESULT.datum.crestNavdFt - ND.heightFt) * 0.3048;
const CELL = 25;
const HALF_M = 150;

type Pt = [number, number];
/** Valley axis from the dam: legs of [length m, turn from east deg]. */
const legs = (list: [number, number][]): Pt[] => {
  const p: Pt[] = [[0, 0]];
  for (const [L, deg] of list) {
    const [e, n] = p[p.length - 1];
    const a = (deg * Math.PI) / 180;
    p.push([e + L * Math.cos(a), n + L * Math.sin(a)]);
  }
  return p;
};

/** A flat-floored valley (300 m wide, 0.001 downhill along its axis) routed with the ND00199 breach, measured by valley km. */
async function flood(axis: Pt[]) {
  const cum = [0];
  for (let i = 1; i < axis.length; i++) cum.push(cum[i - 1] + Math.hypot(axis[i][0] - axis[i - 1][0], axis[i][1] - axis[i - 1][1]));
  const near = (e: number, n: number) => {
    let d = Infinity;
    let s = 0;
    for (let i = 1; i < axis.length; i++) {
      const [ae, an] = axis[i - 1];
      const L = cum[i] - cum[i - 1];
      const ue = (axis[i][0] - ae) / L;
      const un = (axis[i][1] - an) / L;
      const t = Math.max(0, Math.min(L, (e - ae) * ue + (n - an) * un));
      const q = Math.hypot(e - ae - t * ue, n - an - t * un);
      if (q < d) [d, s] = [q, cum[i - 1] + t];
    }
    return { d, s };
  };
  const es = axis.map((q) => q[0]);
  const ns = axis.map((q) => q[1]);
  const [e0, e1] = [Math.min(...es) - 800, Math.max(...es) - 100]; // cut just short of the valley's end, so it drains out
  const [n0, n1] = [Math.min(...ns) - 800, Math.max(...ns) + 800];
  const W = Math.ceil((e1 - e0) / CELL);
  const H = Math.ceil((n1 - n0) / CELL);
  const at = Array.from({ length: W * H }, (_, k) => near(e0 + ((k % W) + 0.5) * CELL, n0 + (H - Math.floor(k / W) - 0.5) * CELL));
  const g: DemGrid = {
    bbox: [LOC.lon + e0 / KX, LOC.lat + n0 / KY, LOC.lon + (e0 + W * CELL) / KX, LOC.lat + (n0 + H * CELL) / KY],
    width: W,
    height: H,
    cellM: CELL,
    z: Float32Array.from(at, ({ d, s }) => BED0 - 0.001 * s + (d < 15 ? 0 : 0.4) + Math.min(25, Math.max(0, d - HALF_M) * 0.1) + 0.0005 * d),
  };
  const r = await buildRoutedFlood(ND, RESULT, g, { method: "spread", inputs: { ...INPUTS, u: [1, 0], lastX: 1e5 } });
  assert.ok(r.ok, r.ok ? "" : r.reason);
  const km = Array.from({ length: Math.floor(cum[cum.length - 1] / 1000) }, () => ({ n: 0, wet: 0, sum: 0, arr: 0, arrN: 0 }));
  at.forEach(({ d, s }, k) => {
    const c = km[Math.floor(s / 1000)];
    if (!c || d > HALF_M - CELL || s < 200) return;
    c.n++;
    c.sum += r.depthFt[k];
    if (r.depthFt[k] < 0.1) return;
    c.wet++;
    if (d < 2 * CELL) {
      c.arr += r.arrivalHr![k];
      c.arrN++;
    }
  });
  const pts = r.centerline.pts;
  const end = pts[pts.length - 1];
  return {
    x: end.x,
    valleyM: near(end.e, end.n).s,
    pts,
    km: km.map((c) => ({ depthFt: c.sum / c.n, wet: c.wet / c.n, arrivalHr: c.arr / c.arrN })),
  };
}

describe("channelDistances", () => {
  /** A cell-to-cell path (25 m) along a line at `deg` to the grid. */
  const stairs = (deg: number, n = 400) => {
    const a = (deg * Math.PI) / 180;
    return Array.from({ length: n }, (_, i) => ({ e: i * 25, n: Math.round(i * Math.tan(a)) * 25 }));
  };

  it("a straight channel measures its true length at any slant to the grid (the raw path runs up to 8 % over)", () => {
    for (const deg of [0, 5, 10, 22.5, 30, 45]) {
      const p = stairs(deg);
      const x = channelDistances(p, 25, 70);
      const last = p[p.length - 1];
      const straight = Math.hypot(last.e, last.n);
      assert.equal(x[0], 70);
      assert.ok(Math.abs(x[x.length - 1] - 70 - straight) < 0.005 * straight, `${deg} deg: ${x[x.length - 1] - 70} vs ${straight}`);
      for (let i = 1; i < x.length; i++) assert.ok(x[i] > x[i - 1]);
    }
  });

  it("one point is its own start", () => {
    assert.deepEqual([...channelDistances([{ e: 5, n: 5 }], 25, 70)], [70]);
    assert.equal(channelDistances([], 25, 0).length, 0);
  });
});

describe("the routed flood follows a valley round its bends", () => {
  const straight = flood(legs([[11000, 0]]));

  it("a straight valley keeps the distance along the dam's bearing", async () => {
    const { pts } = await straight;
    for (const p of pts) assert.ok(Math.abs(p.x - p.e) < 15, `${p.x} vs ${p.e}`);
  });

  const meander: Pt[] = Array.from({ length: 126 }, (_, i) => [i * 75, 400 * (1 - Math.cos((2 * Math.PI * i * 75) / 3000))]);
  const cases: [string, Pt[]][] = [
    ["a 45 degree turn", legs([[2500, 0], [3000, 45], [4000, 0]])],
    ["a 60 degree turn", legs([[2500, 0], [3000, 60], [4000, 0]])],
    ["a 90 degree turn", legs([[2500, 0], [3000, 90], [4000, 0]])],
    ["a double-back", legs([[3500, 0], [1500, 90], [2000, 180], [1500, 90], [3500, 0]])],
    ["a smooth meander", meander],
  ];
  for (const [name, axis] of cases) {
    it(name, async () => {
      const ref = (await straight).km;
      const r = await flood(axis);
      // The length: the valley's own, less the corners the stream cuts.
      assert.ok(Math.abs(r.x - r.valleyM) < 0.02 * r.valleyM, `channel ${r.x.toFixed(0)} m, valley ${r.valleyM.toFixed(0)} m`);
      // Every km of the valley floor is wet, about as deep as in the straight valley, and no sooner.
      r.km.forEach((k, i) => {
        const s = ref[Math.min(i, ref.length - 1)];
        const what = `km ${i}: ${k.depthFt.toFixed(2)} ft, ${(100 * k.wet).toFixed(0)} % wet, ${k.arrivalHr.toFixed(2)} hr; straight ${s.depthFt.toFixed(2)} ft, ${s.arrivalHr.toFixed(2)} hr`;
        assert.ok(k.wet > 0.98, what);
        assert.ok(k.depthFt > 0.9 * s.depthFt, what);
        if (i < ref.length) assert.ok(k.arrivalHr > 0.95 * s.arrivalHr, what);
      });
    });
  }
});
