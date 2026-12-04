import { test } from "node:test";
import assert from "node:assert/strict";
import { manifestDiffs } from "./check-engine-source.mjs";

function base() {
  return {
    engineVersion: "crest-desk-engine 2026.12.01",
    files: { "engine.ts": "aaaa0000", "fill.ts": "bbbb1111" },
  };
}

test("identical manifests have no differences", () => {
  assert.deepEqual(manifestDiffs(base(), base()), []);
});

test("an engine-version difference is reported", () => {
  const remote = base();
  remote.engineVersion = "crest-desk-engine 2026.12.02";
  const diffs = manifestDiffs(base(), remote);
  assert.equal(diffs.length, 1);
  assert.match(diffs[0], /engine version/);
});

test("a file-hash difference is reported", () => {
  const remote = base();
  remote.files["engine.ts"] = "cccc2222";
  const diffs = manifestDiffs(base(), remote);
  assert.equal(diffs.length, 1);
  assert.match(diffs[0], /engine\.ts: hash differs/);
});

test("a file only in the source is reported", () => {
  const remote = base();
  remote.files["new.ts"] = "dddd3333";
  const diffs = manifestDiffs(base(), remote);
  assert.ok(diffs.some((d) => d.includes("new.ts") && d.includes("not in this repo")));
});

test("a file missing from the source is reported", () => {
  const remote = base();
  delete remote.files["fill.ts"];
  const diffs = manifestDiffs(base(), remote);
  assert.ok(diffs.some((d) => d.includes("fill.ts") && d.includes("not in the source")));
});
