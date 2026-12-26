import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { analyze } from "./engine.ts";
import { floodStrip } from "./floodstrip.ts";
import { fetchNd911, nd911AutoPatch, nd911LeaveOutPatch, nd911LookupPatch, nd911State, wantsNd911Lookup, type Nd911Cache } from "./nd911.ts";
import { loadNdData, prefillPatch } from "./nd-dams.ts";
import { analysisOfRecord, receptorPoints } from "./results.ts";
import { blankDam, SAMPLE_DAMS } from "./samples.ts";
import type { DamRecord, ReceptorSample, ReceptorSeed, ResultsOfRecord } from "./types.ts";

const PAGE = JSON.parse(readFileSync(new URL("./__fixtures__/nd911_nd00199.json", import.meta.url), "utf8"));
const fake = async () => ({ ok: true, status: 200, json: async () => PAGE });
const data = await loadNdData();

describe("real receptors: picked ND dams screen ND 911 points, samples keep the generic seeds", () => {
  const sample = SAMPLE_DAMS.find((d) => d.nid === "ND00199")!;
  const base = blankDam();
  const pick = prefillPatch(data.byNid.get("ND00199")!, data).patch;
  const fromPick: DamRecord = { ...base, ...pick };
  // Screening tests: the sample's tied elevations and geometry with the pick's receptor settings.
  const picked: DamRecord = {
    ...sample,
    receptors: pick.receptors!,
    receptorSource: pick.receptorSource,
    judgmentAsProbable: pick.judgmentAsProbable,
  };

  it("samples and blank records keep their generic seeds; a pick drops them", () => {
    assert.ok(sample.receptors.length > 0 && sample.receptorSource === undefined);
    assert.ok(base.receptors.length > 0 && base.receptorSource === undefined);
    assert.deepEqual(fromPick.receptors, []);
    assert.equal(fromPick.receptorSource, "nd911");
    assert.equal(fromPick.judgmentAsProbable, false, "judgment zone screens ND MEDIUM");
  });

  it("before the lookup the screen holds at Review instead of reading Low on an empty list", () => {
    const r = analyze(picked);
    assert.equal(r.screen.level, "Review");
    assert.match(r.screen.label, /911 points not looked up/);
  });

  it("looks up once, adds every point inside the strip once, and later removals stick", async () => {
    const r = analyze(picked);
    const strip = floodStrip(picked, r).strip!;
    assert.equal(wantsNd911Lookup(picked, nd911State(picked, strip, true)), true);
    const withCache: DamRecord = { ...picked, nd911: await fetchNd911(strip, fake, new Date("2026-10-31T00:00:00Z")) };
    const st = nd911State(withCache, strip, true);
    assert.equal(st.state, "ready");
    const p = nd911AutoPatch(withCache, st, r)!;
    assert.ok(p && p.nd911AutoAdded);
    const inside = st.state === "ready" ? st.table.rows.length : -1;
    assert.equal(p.receptors!.length, inside);
    assert.ok(p.receptors!.every((s) => s.source === "nd911"));
    const done: DamRecord = { ...withCache, ...p };
    assert.equal(nd911AutoPatch(done, nd911State(done, strip, true), r), null);
    assert.equal(wantsNd911Lookup(done, nd911State(done, strip, true)), false);
    const cleared: DamRecord = { ...done, ...nd911LeaveOutPatch(done, undefined, st.state === "ready" ? st.table : null) };
    assert.deepEqual(cleared.receptors, []);
    assert.equal(nd911AutoPatch(cleared, nd911State(cleared, strip, true), r), null);
    const screened = analyze(done);
    assert.doesNotMatch(screened.screen.label, /911 points not looked up/);
    assert.match(screened.screen.label, /911 ground heights not looked up/);
    assert.ok(!/flagged: judgment zone\)/.test(screened.screen.label) || /Medium/.test(screened.screen.label));
  });

  it("samples never auto-add", () => {
    const r = analyze(sample);
    const strip = floodStrip(sample, r).strip!;
    assert.equal(wantsNd911Lookup(sample, nd911State(sample, strip, true)), false);
  });
});

describe("911 homes are sampled at the house, not on the desk's straight valley", () => {
  const sample = SAMPLE_DAMS.find((d) => d.nid === "ND00199")!;
  const setUp = async (keepLoc = true) => {
    const bare: DamRecord = { ...sample, classOfRecord: undefined, receptors: [], receptorSource: "nd911" };
    const r = analyze(bare);
    const strip = floodStrip(bare, r).strip!;
    const withCache: DamRecord = { ...bare, nd911: await fetchNd911(strip, fake, new Date("2026-10-31T00:00:00Z")) };
    const added = { ...withCache, ...nd911AutoPatch(withCache, nd911State(withCache, strip, true), r)! } as DamRecord;
    const receptors = added.receptors.map((s): ReceptorSeed => {
      const { lon, lat, ...rest } = s;
      return keepLoc ? { ...rest, lon, lat, padSource: "dem" } : { ...rest, padSource: "dem" };
    });
    assert.ok(receptors.length > 0);
    return { ...added, receptors };
  };
  const pointOf = (d: DamRecord, s: ReceptorSeed) => d.nd911!.points.find((p) => p.nguid === s.sourceRef)!;
  /** A run whose saved samples were read at `at`, all dry. */
  const run = (d: DamRecord, at: (s: ReceptorSeed) => { lon: number; lat: number }): ResultsOfRecord => ({
    source: "lisflood",
    label: "LISFLOOD-FP (test)",
    files: ["res.max"],
    importedAt: "2026-12-01T00:00:00.000Z",
    crs: "EPSG:32614",
    stats: { peakDepthFt: 9, peakDepthAllFt: 12, wetAc: 100, wetAcAll: 120, farthestKm: 5, maxVelocityFps: 4, arrivalMaxHr: 10, nearestWetM: 5, edgeWetCells: 0, coverKm: 20, cellM: 30, cells: 1, breachLon: 0, breachLat: 0 },
    samples: d.receptors.map((s): ReceptorSample => ({ id: s.id, covered: true, depthFt: 0, velocityFps: 0, arrivalHr: null, ...at(s) })),
    warnings: [],
  });

  it("an added home keeps the address point's own lon/lat and is placed there", async () => {
    const d = await setUp();
    for (const s of d.receptors) assert.deepEqual([s.lon, s.lat], [pointOf(d, s).lon, pointOf(d, s).lat]);
    for (const p of receptorPoints(d, analyze(d))) assert.equal(p.placed, "mapped");
  });

  it("a record saved before that takes the location back from its saved lookup", async () => {
    const d = await setUp(false);
    assert.ok(d.receptors.every((s) => s.lon === undefined));
    const pts = receptorPoints(d, analyze(d));
    assert.equal(pts.length, d.receptors.length);
    d.receptors.forEach((s, i) => assert.deepEqual([pts[i].placed, pts[i].lon, pts[i].lat], ["mapped", pointOf(d, s).lon, pointOf(d, s).lat]));
    assert.ok(!analysisOfRecord({ ...d, resultsOfRecord: run(d, (s) => pointOf(d, s)) }, analyze(d)).result.screen.reasons.some((x) => /without a mapped location/.test(x)));
  });

  it("a run's samples saved off the straight valley are not read as the house being dry", async () => {
    const d = await setUp(false);
    // About 150 m north of the house: where an old record's straight valley could have put it.
    const old = { ...d, resultsOfRecord: run(d, (s) => ({ lon: pointOf(d, s).lon, lat: pointOf(d, s).lat + 0.00135 })) };
    const a = analysisOfRecord(old, analyze(old)).result;
    assert.equal(a.screen.level, "Review", a.screen.label);
    assert.ok(a.flood.receptors.every((r) => r.unresolved && /re-import the run/.test(r.rankReason)), a.flood.receptors[0].rankReason);
    const good = { ...d, resultsOfRecord: run(d, (s) => pointOf(d, s)) };
    assert.equal(analysisOfRecord(good, analyze(good)).result.screen.level, "Low");
  });

  it("a home whose location is not on the record is unresolved, not sampled on the valley line", async () => {
    const d = { ...(await setUp(false)), nd911: undefined };
    const at = new Map(receptorPoints(d, analyze(d)).map((p) => [p.id, p]));
    const a = analysisOfRecord({ ...d, resultsOfRecord: run(d, (s) => at.get(s.id)!) }, analyze(d)).result;
    assert.equal(a.screen.level, "Review", a.screen.label);
    assert.match(a.flood.receptors[0].rankReason, /look the 911 points up again/);
  });

  it("a new lookup does not lose the location of a home it no longer lists", async () => {
    const d = await setUp(false);
    const first = d.receptors[0];
    const fewer: Nd911Cache = { ...d.nd911!, points: d.nd911!.points.filter((p) => p.nguid !== first.sourceRef) };
    const next = { ...d, ...nd911LookupPatch(d, fewer) } as DamRecord;
    assert.equal(next.nd911, fewer);
    assert.deepEqual([next.receptors[0].lon, next.receptors[0].lat], [pointOf(d, first).lon, pointOf(d, first).lat]);
  });
});
