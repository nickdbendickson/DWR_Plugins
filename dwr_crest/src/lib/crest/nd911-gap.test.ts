// Homes a later flood reaches (a terrain layer, a changed input, an imported run) after the first 911 lookup: added,
// or counted against the screen, never silently left out. Homes the user took out stay out.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { analyze } from "./engine.ts";
import { exportDamJson } from "./export.ts";
import { floodStrip, type FloodStrip } from "./floodstrip.ts";
import {
  fetchNd911,
  nd911AddPatch,
  nd911AutoPatch,
  nd911Bbox,
  nd911Gap,
  nd911LeaveOutPatch,
  nd911LookupPatch,
  nd911RunKey,
  nd911State,
  seedId,
  wantsNd911Lookup,
} from "./nd911.ts";
import type { OutlineState } from "./outline.ts";
import { analysisOfRecord } from "./results.ts";
import { SAMPLE_DAMS } from "./samples.ts";
import { withHomesGap } from "./screen-holds.ts";
import { recordFromFile } from "./desk-file.ts";
import { triageDam } from "./triage.ts";
import type { DamRecord, ResultsOfRecord } from "./types.ts";

const PAGE = JSON.parse(readFileSync(new URL("./__fixtures__/nd911_nd00199.json", import.meta.url), "utf8"));
const fake = async () => ({ ok: true, status: 200, json: async () => PAGE });

const bare: DamRecord = {
  ...SAMPLE_DAMS.find((d) => d.nid === "ND00199")!,
  classOfRecord: undefined,
  receptors: [],
  receptorSource: "nd911",
};
const desk = analyze(bare);
const strip = floodStrip(bare, desk).strip!;
const looked: DamRecord = { ...bare, ...nd911LookupPatch(bare, await fetchNd911(strip, fake, new Date("2026-10-31T00:00:00Z"))) };
/** A terrain layer over the whole looked-up box: it floods homes the straight strip misses. */
const boxed = (pad = 0): FloodStrip => {
  const [w, s, e, n] = looked.nd911!.bbox;
  const ring = [[w - pad, s - pad], [e + pad, s - pad], [e + pad, n + pad], [w - pad, n + pad], [w - pad, s - pad]];
  return { ...strip, features: [{ ...strip.features[0], geometry: { type: "Polygon", coordinates: [ring] } }] } as unknown as FloodStrip;
};
const layer = boxed();
const padded = (d: DamRecord): DamRecord => ({ ...d, receptors: d.receptors.map((r) => ({ ...r, padSource: "dem", padFt: 40 })) });
/** The dam after its first Flood step: the homes inside the strip are on it. */
const first = padded({ ...looked, ...nd911AutoPatch(looked, nd911State(looked, strip, true), desk)! });
/** The same, saved by a Crest that did not record what the user removed. */
const legacy: DamRecord = { ...first, nd911Removed: undefined };
const newHomes = looked.nd911!.points.length - first.receptors.length;
const gapOn = (d: DamRecord, area: FloodStrip | null, against = "routed flood", fromRun = false) => nd911Gap(d, nd911State(d, area, true, against), against, fromRun);

describe("a later flood reaches homes the first lookup did not add", () => {
  it("the fixture has some", () => {
    assert.ok(first.receptors.length > 0 && newHomes > 0, `${first.receptors.length} in the strip, ${newHomes} more in the layer`);
    assert.equal(gapOn(first, strip, "flood strip"), null);
  });

  it("they are added, and the ones already there keep their classification", () => {
    const d = { ...first, receptors: first.receptors.map((r) => ({ ...r, habitable: false })) };
    const p = nd911AutoPatch(d, nd911State(d, layer, true, "routed flood"), desk)!;
    assert.ok(p, "nothing was added for the new layer");
    assert.equal(p.receptors!.length, looked.nd911!.points.length);
    assert.deepEqual(p.receptors!.slice(0, d.receptors.length), d.receptors);
    const next = { ...d, ...p };
    assert.equal(nd911AutoPatch(next, nd911State(next, layer, true), desk), null, "nothing left to add");
    assert.equal(gapOn(next, layer), null);
  });

  it("a home the user removed stays out, with the strip and with the layer, until it is added again", () => {
    const id = first.receptors[0].id;
    const st = nd911State(first, strip, true);
    const out = { ...first, ...nd911LeaveOutPatch(first, [id], st.state === "ready" ? st.table : null) };
    assert.ok(!out.receptors.some((r) => r.id === id));
    assert.equal(nd911AutoPatch(out, nd911State(out, strip, true), desk), null);
    const more = { ...out, ...nd911AutoPatch(out, nd911State(out, layer, true), desk)! };
    assert.ok(!more.receptors.some((r) => r.id === id), "the new layer brought a removed home back");
    assert.equal(more.receptors.length, looked.nd911!.points.length - 1);
    assert.equal(gapOn(more, layer), null, "a home left out on purpose does not hold the screen");
    const t = nd911State(more, layer, true);
    assert.ok(t.state === "ready");
    const back = { ...more, ...nd911AddPatch(more, t.table.rows.filter((r) => !r.added), desk, t.table) };
    assert.ok(back.receptors.some((r) => r.id === id) && !back.nd911Removed!.includes(id));
  });

  it("a flood past the looked-up box is looked up again, and holds the screen until it is", () => {
    const wide = boxed(0.02);
    const st = nd911State(first, wide, true, "routed flood");
    assert.equal(st.state, "lookup");
    assert.equal(wantsNd911Lookup(first, st), true);
    const g = gapOn(first, wide)!;
    assert.equal(g.homes, null, "how many is not known");
    assert.equal(withHomesGap(analyze(first), g).screen.level, "Review");
    assert.ok(nd911Bbox(wide)[0] < looked.nd911!.bbox[0]);
  });
});

describe("a record saved before removals were kept", () => {
  it("is never added to by itself: a home missing from it may have been removed on purpose", () => {
    assert.equal(nd911AutoPatch(legacy, nd911State(legacy, layer, true), desk), null);
    assert.equal(wantsNd911Lookup(legacy, nd911State(legacy, boxed(0.02), true)), false);
  });

  it("holds the screen, the run of record, the report's dam.json and the triage at the count", () => {
    const before = analyze(legacy);
    assert.equal(before.screen.level, "Low", before.screen.label);
    const g = gapOn(legacy, layer)!;
    assert.equal(g.homes, newHomes);
    const a = withHomesGap(before, g);
    assert.equal(a.screen.level, "Review");
    assert.equal(a.screen.label, `Review (${newHomes} home${newHomes === 1 ? "" : "s"} not screened)`);
    assert.match(a.screen.reasons[0], new RegExp(`^${newHomes} homes? inside the routed flood `));
    assert.equal(before.screen.level, "Low", "the analysis handed in is not changed");
    const j = JSON.parse(exportDamJson(legacy, a));
    assert.ok(JSON.stringify(j).includes("not screened"));
    const none = { state: "build", message: "" } as OutlineState;
    const t = triageDam(legacy, a, none);
    assert.notEqual(t.recommendation, "trivial");
    assert.ok(t.reasons.some((r) => r.startsWith(`${newHomes} home`)), JSON.stringify(t.reasons));
  });

  it("the user settles it by adding them or by leaving them out, and the record is then kept up to date", () => {
    const st = nd911State(legacy, layer, true);
    assert.ok(st.state === "ready");
    const rows = st.table.rows.filter((r) => !r.added);
    const added = { ...legacy, ...nd911AddPatch(legacy, rows, desk, st.table) };
    assert.equal(gapOn(added, layer), null);
    assert.deepEqual(added.nd911Removed, []);
    const left = { ...legacy, ...nd911LeaveOutPatch(legacy, rows.map((r) => seedId(r.nguid, r.lon, r.lat)), st.table) };
    assert.equal(left.receptors.length, legacy.receptors.length);
    assert.equal(gapOn(left, layer), null);
    assert.equal(nd911AutoPatch(left, nd911State(left, layer, true), desk), null);
    // Only some of them: still not settled, still held.
    if (rows.length > 1) {
      const some = { ...legacy, ...nd911AddPatch(legacy, rows.slice(0, 1), desk, st.table) };
      assert.equal(some.nd911RemovedPartial, true);
      assert.equal(nd911AutoPatch(some, nd911State(some, layer, true), desk), null, "nothing is added by itself yet");
      assert.equal(gapOn(some, layer)!.homes, rows.length - 1);
    }
  });

  it("homes taken out one at a time stay out, and the count goes down to nothing", () => {
    const st = nd911State(legacy, layer, true);
    assert.ok(st.state === "ready");
    // One that was on the record, then each missing one by itself.
    const ids = [legacy.receptors[0].id, ...st.table.rows.filter((r) => !r.added).map((r) => seedId(r.nguid, r.lon, r.lat))];
    let d = legacy;
    ids.forEach((id, i) => {
      const now = nd911State(d, layer, true);
      assert.ok(now.state === "ready");
      d = { ...d, ...nd911LeaveOutPatch(d, [id], now.table) };
      assert.ok(d.nd911Removed!.includes(id), "what the user left out was not kept");
      assert.equal(gapOn(d, layer)?.homes ?? 0, newHomes - i);
      assert.equal(!!d.nd911RemovedPartial, i < ids.length - 1);
      assert.equal(nd911AutoPatch(d, nd911State(d, layer, true), desk), null);
    });
    assert.deepEqual([...d.nd911Removed!].sort(), [...ids].sort());
  });

  it("the partial list survives a saved desk file", () => {
    const st = nd911State(legacy, layer, true);
    assert.ok(st.state === "ready");
    const d = { ...legacy, ...nd911LeaveOutPatch(legacy, [legacy.receptors[0].id], st.table) };
    const back = recordFromFile(JSON.parse(JSON.stringify(d)))!;
    assert.equal(back.nd911RemovedPartial, true);
    assert.equal(nd911AutoPatch(back, nd911State(back, layer, true), desk), null);
  });
});

describe("what the hold does to the class", () => {
  const g = { homes: 3, against: "routed flood" };
  it("a High stays High and says what is missing; anything lower reads Review", () => {
    const a = analyze(first);
    const at = (level: "High" | "Medium", label: string) => withHomesGap({ ...a, screen: { ...a.screen, level, label } }, g).screen;
    assert.deepEqual([at("High", "High").level, at("High", "High").label], ["High", "High (3 homes not screened)"]);
    assert.equal(at("High", "High (flagged)").label, "High (flagged; 3 homes not screened)");
    assert.deepEqual([at("Medium", "Medium").level, at("Medium", "Medium").label], ["Review", "Review (3 homes not screened; Medium on the desk screen)"]);
  });
  it("no gap for a sample dam, before the first lookup, or with no elevations (each has its own hold)", () => {
    assert.equal(gapOn({ ...first, receptorSource: undefined }, layer), null);
    assert.equal(gapOn({ ...first, nd911AutoAdded: undefined }, layer), null);
    assert.equal(gapOn({ ...first, crestFt: Number.NaN }, null), null);
    assert.equal(gapOn(first, null)!.homes, null);
  });
});

describe("an imported run of record floods its own homes", () => {
  const run = (over: Partial<ResultsOfRecord> = {}): ResultsOfRecord => ({
    source: "lisflood",
    label: "LISFLOOD-FP (test)",
    files: ["res.max"],
    importedAt: "2026-12-01T00:00:00.000Z",
    crs: "EPSG:32614",
    stats: { peakDepthFt: 9, peakDepthAllFt: 12, wetAc: 100, wetAcAll: 120, farthestKm: 5, maxVelocityFps: 4, arrivalMaxHr: 10, nearestWetM: 5, edgeWetCells: 0, coverKm: 20, cellM: 30, cells: 1, breachLon: 0, breachLat: 0 },
    samples: first.receptors.map((r) => ({ id: r.id, covered: true, depthFt: 0, velocityFps: 0, arrivalHr: null, lon: r.lon!, lat: r.lat! })),
    warnings: [],
    ...over,
  });
  it("homes in the run's flood that are not on the record hold the run's Low", () => {
    const d = { ...legacy, resultsOfRecord: run() };
    const g = gapOn(d, layer, "LISFLOOD-FP (test) run", true)!;
    assert.equal(g.homes, newHomes);
    const s = analysisOfRecord(d, withHomesGap(analyze(d), g)).result.screen;
    assert.equal(s.level, "Review", s.label);
    assert.match(s.label, /not screened/);
  });
  it("a run that is not loaded holds unless its flood was checked before", () => {
    const d = { ...first, resultsOfRecord: run() };
    const g = gapOn(d, strip, "flood strip", false)!;
    assert.equal(g.homes, null);
    assert.match(withHomesGap(analyze(d), g).screen.reasons[0], /import the run again/i);
    const checked = { ...d, nd911RunKey: nd911RunKey(d.resultsOfRecord!) };
    assert.equal(gapOn(checked, strip, "flood strip", false), null);
    assert.equal(nd911RunKey(run({ importedAt: "2027-01-01T00:00:00.000Z", samples: [] })), checked.nd911RunKey, "the same run again");
    const other = run({ files: ["other.max"] });
    assert.ok(gapOn({ ...checked, resultsOfRecord: other }, strip, "flood strip", false), "another run is not covered by the first one's check");
  });
});
