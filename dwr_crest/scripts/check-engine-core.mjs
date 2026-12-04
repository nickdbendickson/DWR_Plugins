#!/usr/bin/env node
// Verify the shared crest engine core against scripts/core-manifest.json.
//
// The 14 files below are the shared engine core: byte-identical across damit, damit-desk and DWR_Plugins. The only
// per-app differences (datum grid, caveat wording, product name, build version) are injected through
// src/lib/crest/engine-config.ts, which is NOT a core file. This check recomputes the sha256 of each core file and
// compares it to the committed manifest; drift (a hand-edited core file whose manifest was not regenerated) fails the
// check and names the file. It replaces the old line-by-line crest engine-sync, which compared against the other
// repo's live main — the hash is pinned, so the #589/#239 circular deadlock cannot recur.
//
//   node scripts/check-engine-core.mjs           verify (CI; exit 1 on drift)
//   node scripts/check-engine-core.mjs --write    regenerate the manifest after an intended engine change
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const crestDir = join(here, "..", "src", "lib", "crest");
const manifestPath = join(here, "core-manifest.json");

// The shared core fileset. Keep this list and ENGINE_VERSION (src/lib/crest/engine.ts) in step; a file added to or
// removed from the engine core is added or removed here and the manifest regenerated with --write.
const CORE_FILES = [
  "acer.ts",
  "aoi.ts",
  "breach.ts",
  "engine.ts",
  "extent.ts",
  "fill.ts",
  "floodstrip.ts",
  "flowlines.ts",
  "outline.ts",
  "routing.ts",
  "sections.ts",
  "seeds.ts",
  "spread.ts",
  "warnings.ts",
];

function sha256(file) {
  return createHash("sha256").update(readFileSync(join(crestDir, file))).digest("hex");
}

function engineVersion() {
  const src = readFileSync(join(crestDir, "engine.ts"), "utf8");
  const m = src.match(/ENGINE_VERSION\s*=\s*"([^"]+)"/);
  return m ? m[1] : null;
}

const hashes = Object.fromEntries(CORE_FILES.map((f) => [f, sha256(f)]));
const current = { engineVersion: engineVersion(), files: hashes };

if (process.argv.includes("--write")) {
  writeFileSync(manifestPath, JSON.stringify(current, null, 2) + "\n");
  console.log(`core-manifest.json written: ${CORE_FILES.length} files, engine ${current.engineVersion}`);
  process.exit(0);
}

let manifest;
try {
  manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
} catch {
  console.error("core-manifest.json missing or unreadable. Generate it with: node scripts/check-engine-core.mjs --write");
  process.exit(1);
}

const problems = [];
if (manifest.engineVersion !== current.engineVersion) {
  problems.push(`engine version: manifest ${manifest.engineVersion} vs source ${current.engineVersion}`);
}
const manifestFiles = manifest.files ?? {};
for (const f of CORE_FILES) {
  if (!(f in manifestFiles)) problems.push(`${f}: not in manifest`);
  else if (manifestFiles[f] !== hashes[f]) problems.push(`${f}: hash drift (manifest ${manifestFiles[f].slice(0, 12)}… vs source ${hashes[f].slice(0, 12)}…)`);
}
for (const f of Object.keys(manifestFiles)) {
  if (!CORE_FILES.includes(f)) problems.push(`${f}: in manifest but not in CORE_FILES`);
}

if (problems.length) {
  console.error("Engine core does not match core-manifest.json:");
  for (const p of problems) console.error(`  - ${p}`);
  console.error("\nIf the change to the core was intended, regenerate: node scripts/check-engine-core.mjs --write");
  console.error("If a per-app value drifted into a core file, move it into src/lib/crest/engine-config.ts instead.");
  process.exit(1);
}

console.log(`Engine core matches manifest: ${CORE_FILES.length} files, engine ${current.engineVersion}.`);
