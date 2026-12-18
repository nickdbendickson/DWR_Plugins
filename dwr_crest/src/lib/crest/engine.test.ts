import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { analyze } from "./engine.ts";
import { SAMPLE_DAMS, blankDam, withSampleSeeds } from "./samples.ts";
import { dwr2801 } from "./fixtures.ts";

describe("crest engine", () => {
  it("analyzes every sample and a blank record without throwing", () => {
    for (const dam of SAMPLE_DAMS) {
      const a = analyze(dam);
      assert.ok(Number.isFinite(a.breach.peakCfs), dam.id);
      assert.ok(a.breach.series.length > 2, dam.id);
    }
    const blank = analyze(blankDam());
    assert.equal(blank.datum.offsetFt, null);
  });

  it("notes a routed peak past 1.5× the Froehlich (1995) check (Edenville 2020), and not an ordinary one", () => {
    const eden = { ...blankDam(), id: "Edenville", name: "Edenville", heightFt: 54, lengthFt: 1500, crestFt: 681.5, streambedFt: 627.5, spillwayFt: 675.2, normalPoolFt: 675.2, storageAcFt: 57000, surfaceAreaAc: 2900, statedDatum: "NAVD88" as const, failureMode: "piping" as const, method: "froehlich" as const, startPool: "elevation" as const, startPoolFt: 680.1 };
    const a = analyze(eden);
    assert.ok(a.breach.peakCfs > 1.5 * a.breach.empiricalPeakCfs);
    assert.ok(a.breach.notes.some((n) => /× the Froehlich \(1995\) check/.test(n)));
    for (const dam of SAMPLE_DAMS) assert.ok(!analyze(dam).breach.notes.some((n) => /× the Froehlich \(1995\) check/.test(n)), dam.id);
  });

  it("DWR-2801 Froehlich 2008 piping: 100 ft average width, 0.94 h formation (Runner)", () => {
    const a = analyze(dwr2801());
    assert.ok(Math.abs(a.breach.widthFt - 100) < 1, `width ${a.breach.widthFt}`);
    assert.ok(Math.abs(a.breach.timeHr - 0.944) < 0.01, `tf ${a.breach.timeHr}`);
  });

  it("ties a 0–300 ft local record to the DEM crest", () => {
    const a = analyze(SAMPLE_DAMS[1]);
    assert.equal(a.datum.crestNavdFt, 1629);
    assert.ok(Math.abs((a.datum.offsetFt ?? 0) - (1629 - 120.7)) < 1e-9);
    assert.ok(Math.abs((a.datum.streambedNavdFt ?? 0) - (100 + 1629 - 120.7)) < 1e-9);
  });

  it("a 0–300 ft local crest with no DEM crest is held at Review, not silently tied to 1000 ft", () => {
    const local = SAMPLE_DAMS[1];
    const a = analyze({ ...local, demCrestFt: Number.NaN });
    // No fabricated offset: the stated crest is left unconverted, offset is null.
    assert.equal(a.datum.offsetFt, null, "offset must be null when the crest cannot be tied");
    assert.equal(a.datum.crestNavdFt, local.crestFt, "crest must stay the stated local value, never 1000 ft");
    assert.notEqual(a.datum.crestNavdFt, 1000, "must not fall back to the old fabricated 1000 ft");
    // The user is warned and screening is held, rather than fed invented elevations.
    assert.ok(a.datum.warnings.some((w) => w.startsWith("No DEM tie")), "a No DEM tie warning is raised");
    assert.equal(a.screen.level, "Review", "screen is held at Review");
    assert.equal(a.screen.label, "Review (crest not tied)");
  });

  it("an out-of-band DEM crest leaves the crest unconverted rather than exporting the discarded value", () => {
    const local = SAMPLE_DAMS[1];
    const a = analyze({ ...local, demCrestFt: 4200 }); // above the 500–3,600 band
    assert.equal(a.datum.offsetFt, null, "no offset when the DEM crest is out of band");
    assert.equal(a.datum.crestNavdFt, local.crestFt, "crest stays the stated value, not the discarded 4200 ft");
    assert.ok(a.datum.warnings.some((w) => w.startsWith("No DEM tie")));
    assert.equal(a.screen.level, "Review");
  });
});

import { test } from "node:test";

test("a station-only receptor is placed by the reach length, not the decay scale", () => {
  // station is a 0..1 fraction of the desk reach (lengthM): station 0 at the breach, 1 at the reach
  // end. A 15 km user reach with a single station=0.5 seed (no distanceKm) must land at ~7.5 km down
  // the valley. Before the M3 fix the seed was placed at station * baseM (the decay/width scale,
  // ~4 km here), collapsing it to ~2 km just below the breach where the curve is deepest and fastest,
  // which over-ranked the generic seed's TM 11 zone.
  const d = dwr2801({
    reachKm: 15,
    receptors: [{ id: "s", name: "s", kind: "house", station: 0.5, lateral: 0, padFt: 0 }],
  });
  const r = analyze(d).flood.receptors[0];
  assert.ok(Math.abs(r.station - 0.5) < 0.01, `station round-trips: ${r.station}`);
  assert.ok(Math.abs(r.distanceKm - 7.5) < 0.2, `~7.5 km down the 15 km reach, not collapsed: ${r.distanceKm}`);
  assert.ok(r.distanceKm > 5, `clearly mid-reach, not ~2 km near the breach: ${r.distanceKm}`);
});

test("blankDam leaves elevations blank and does not invent a local-datum offset", () => {
  const d = blankDam();
  assert.equal(d.statedDatum, "NAVD88");
  assert.ok(Number.isNaN(d.crestFt));
  assert.ok(Number.isNaN(d.streambedFt));
  assert.ok(Number.isNaN(d.demCrestFt));
  assert.ok(Number.isNaN(d.spillwayFt));
  assert.ok(Number.isNaN(d.normalPoolFt));
  assert.ok(d.receptors.every((r) => r.source === "sample"));
  const a = analyze(d);
  assert.equal(a.datum.offsetFt, null);
  assert.ok(a.flood.receptors.every((r) => r.sampleSeed === undefined));
  assert.ok(withSampleSeeds(d, a).flood.receptors.every((r) => r.sampleSeed));
});
