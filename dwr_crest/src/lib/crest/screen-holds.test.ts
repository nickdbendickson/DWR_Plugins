// The Review holds analyze() applies, carried to the source of record and the triage (screen-holds.ts). The first
// block runs analyze() and reviewHolds() side by side, so a hold changed or added in the shared engine shows up here.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { analyze, EMPTY_LIST_LABEL } from "./engine.ts";
import type { OutlineState } from "./outline.ts";
import { analysisOfRecord } from "./results.ts";
import { SAMPLE_DAMS } from "./samples.ts";
import { reviewHolds } from "./screen-holds.ts";
import { triageDam } from "./triage.ts";
import type { DamRecord, ReceptorSeed, ResultsOfRecord } from "./types.ts";

const base = (): DamRecord => structuredClone(SAMPLE_DAMS.find((d) => d.id === "nd00199")!);
/** A picked ND dam whose 911 points were looked up and none is inside the flood: only its empty list holds it. */
const clear = (): DamRecord => ({ ...base(), classOfRecord: undefined, receptors: [], receptorSource: "nd911", nd911AutoAdded: true });
const home = (over: Partial<ReceptorSeed> = {}): ReceptorSeed => ({
  id: "nd911-a",
  name: "911: 1 Test St",
  kind: "house",
  station: 0,
  distanceKm: 1,
  lateral: 0,
  padFt: 0,
  source: "nd911",
  sourceRef: "a",
  padSource: "dem",
  lon: -97.3,
  lat: 46.95,
  ...over,
});
const HOLDS: [string, DamRecord, RegExp][] = [
  ["911 points not looked up", { ...clear(), nd911AutoAdded: undefined }, /911 points not looked up/],
  ["elevations missing", { ...clear(), crestFt: Number.NaN }, /elevations missing/],
  ["crest off the DEM crest", { ...clear(), demCrestFt: base().crestFt + 20 }, /crest does not match the DEM/],
  ["local crest with no DEM tie", { ...clear(), statedDatum: "Local", crestFt: 120, streambedFt: 95, demCrestFt: Number.NaN }, /crest not tied/],
  ["911 ground heights not read", { ...clear(), receptors: [home({ padSource: undefined })] }, /911 ground heights not looked up/],
  ["911 pad estimated", { ...clear(), receptors: [home({ padSource: "estimated" })] }, /pad estimated/],
  ["direction unknown, generic seeds only", { ...base(), classOfRecord: undefined, geometry: undefined }, /downstream direction unknown/],
];

const ref = (d: DamRecord, depthFt = 0): ResultsOfRecord => ({
  source: "lisflood",
  label: "LISFLOOD-FP (test)",
  files: ["res.max"],
  importedAt: "2026-12-01T00:00:00.000Z",
  crs: "EPSG:32614",
  stats: { peakDepthFt: 9, peakDepthAllFt: 12, wetAc: 100, wetAcAll: 120, farthestKm: 5, maxVelocityFps: 4, arrivalMaxHr: 10, nearestWetM: 5, edgeWetCells: 0, coverKm: 20, cellM: 30, cells: 1, breachLon: 0, breachLat: 0 },
  samples: d.receptors.map((r) => ({ id: r.id, covered: true, depthFt, velocityFps: 5, arrivalHr: 1, lon: r.lon ?? 0, lat: r.lat ?? 0 })),
  warnings: [],
});
const onRecord = (d: DamRecord, depthFt = 0) => {
  const dam = { ...d, resultsOfRecord: ref(d, depthFt) };
  return analysisOfRecord(dam, analyze(dam)).result;
};
/** A confined, complete terrain layer: the one that lets the triage say "clearly trivial". */
const confined = {
  state: "ready",
  outline: { type: "FeatureCollection", features: [] },
  stats: {
    hitsCorridor: false,
    extent: { wetAc: 40, outerAc: 8, innerAc: 4, sensitivity: 0.3, edgeM: 4000, outShiftM: 20, inShiftM: 10, basis: "routed-probe", stoppedInBasin: false, reachedEdge: false, volumeRatio: 3.5, truncated: false },
  },
  builtAt: "",
  message: null,
  layer: "outline",
} as unknown as OutlineState;

describe("reviewHolds follows analyze()", () => {
  for (const [name, d, label] of HOLDS)
    it(name, () => {
      const a = analyze(d);
      const holds = reviewHolds(d, a);
      assert.equal(a.screen.level, "Review", a.screen.label);
      assert.match(a.screen.label, label);
      assert.equal(holds.length, 1, JSON.stringify(holds));
      assert.match(holds[0].tag, label);
      // The desk's own first sentence, so the two texts cannot drift apart.
      const first = holds[0].reason.split(". ")[0];
      assert.ok(a.screen.reasons.some((r) => r.startsWith(first)), `${first} not in ${JSON.stringify(a.screen.reasons)}`);
    });
  it("no hold: neither says Review", () => {
    const d = { ...clear(), receptors: [home({ padFt: 200 })] };
    assert.equal(analyze(d).screen.level, "Low");
    assert.deepEqual(reviewHolds(d, analyze(d)), []);
  });
  it("an empty list is held by the engine itself, on the desk and on the run", () => {
    assert.equal(analyze(clear()).screen.label, EMPTY_LIST_LABEL);
    assert.equal(onRecord(clear()).screen.label, EMPTY_LIST_LABEL);
    assert.deepEqual(reviewHolds(clear(), analyze(clear())), []);
  });
});

describe("an imported run of record keeps every hold", () => {
  for (const [name, d, label] of HOLDS)
    it(`${name}: Review, not Low`, () => {
      const s = onRecord(d).screen;
      assert.equal(s.level, "Review", s.label);
      if (!/direction/.test(name)) assert.match(s.label, label);
      assert.ok(s.reasons.some((r) => r === reviewHolds(d, analyze(d))[0].reason), JSON.stringify(s.reasons));
    });
  it("with no hold the run's own class stands", () => {
    assert.equal(onRecord({ ...clear(), receptors: [home({ padFt: 200 })] }).screen.label, "Low");
    const wet = { ...clear(), receptors: [home()] };
    assert.equal(onRecord(wet, 9).screen.level, "High");
  });
  it("a High the run gives is held but not hidden", () => {
    const d = { ...clear(), demCrestFt: base().crestFt + 20, receptors: [home()] };
    const s = onRecord(d, 9).screen;
    assert.equal(s.level, "Review");
    assert.equal(s.label, "Review (crest does not match the DEM; High on the imported run)");
  });
});

describe("a held screen is never triaged as clearly trivial", () => {
  // One home, high and dry: with an empty list the triage is uncertain whatever the holds say (triage.test.ts).
  const unlooked = { ...clear(), receptors: [home({ padFt: 200 })], storageAcFt: 20, nd911AutoAdded: undefined } as DamRecord;
  it("911 points not looked up, on a confined complete footprint", () => {
    const looked = { ...unlooked, nd911AutoAdded: true };
    assert.equal(triageDam(looked, analyze(looked), confined).recommendation, "trivial");
    const t = triageDam(unlooked, analyze(unlooked), confined);
    assert.equal(t.recommendation, "uncertain");
    assert.match(t.reasons.join(" "), /911 address points inside the flood strip/);
  });
  it("the same under an imported run", () => {
    const d = { ...unlooked, resultsOfRecord: ref(unlooked) };
    const t = triageDam(d, analysisOfRecord(d, analyze(d)).result, confined);
    assert.equal(t.recommendation, "uncertain");
    assert.match(t.summary, /911 address points inside the flood strip/);
    const looked = { ...d, nd911AutoAdded: true };
    assert.equal(triageDam(looked, analyze(looked), confined).recommendation, "trivial");
  });
});
