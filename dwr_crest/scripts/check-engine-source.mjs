#!/usr/bin/env node
// Verify this repo's shared crest engine-core manifest against the canonical source (damit).
//
// check-engine-core.mjs proves each repo's core files match that repo's OWN scripts/core-manifest.json. That alone
// cannot catch cross-repo drift: edit a core file in one repo, regenerate that repo's manifest with --write, and its
// own check still passes while the three copies silently diverge — the exact failure the shared core was built to
// end. This closes that gap. damit is the canonical source; its damit_crest/scripts/core-manifest.json is the one
// manifest all three must match. Each downstream repo names that source in scripts/core-source.json; this fetches it
// (damit is public, so no token) and fails if this repo's committed manifest differs. In damit itself (no remote in
// core-source.json) there is nothing to compare, so it is a no-op.
//
//   node scripts/check-engine-source.mjs    compare this repo's manifest to the canonical source (CI; exit 1 on drift)
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));

// Compare two parsed core manifests. Returns a list of human-readable differences; an empty list means identical.
// Exported so the test can exercise it without a network call.
export function manifestDiffs(local, remote) {
  const problems = [];
  if (local.engineVersion !== remote.engineVersion) {
    problems.push(`engine version: this repo ${local.engineVersion} vs source ${remote.engineVersion}`);
  }
  const lf = local.files ?? {};
  const rf = remote.files ?? {};
  for (const f of Object.keys(rf)) {
    if (!(f in lf)) problems.push(`${f}: in the source but not in this repo's manifest`);
    else if (lf[f] !== rf[f]) problems.push(`${f}: hash differs (this repo ${lf[f].slice(0, 12)}… vs source ${rf[f].slice(0, 12)}…)`);
  }
  for (const f of Object.keys(lf)) {
    if (!(f in rf)) problems.push(`${f}: in this repo's manifest but not in the source`);
  }
  return problems;
}

async function main() {
  let source;
  try {
    source = JSON.parse(readFileSync(join(here, "core-source.json"), "utf8"));
  } catch {
    console.error("core-source.json is missing or unreadable next to this script.");
    console.error('It must name the canonical source, e.g. {"role":"downstream","remote":{"repo":"nickdbendickson/damit","ref":"main","path":"damit_crest/scripts/core-manifest.json"}}.');
    process.exit(1);
  }

  if (!source.remote) {
    console.log(`This repo is the canonical source of the shared crest engine core (role ${source.role ?? "source"}); nothing to compare.`);
    process.exit(0);
  }

  let local;
  try {
    local = JSON.parse(readFileSync(join(here, "core-manifest.json"), "utf8"));
  } catch {
    console.error("core-manifest.json is missing or unreadable. Generate it with: node scripts/check-engine-core.mjs --write");
    process.exit(1);
  }

  const { repo, ref, path } = source.remote;
  const url = `https://raw.githubusercontent.com/${repo}/${ref}/${path}`;
  let remoteText;
  try {
    const res = await globalThis.fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    remoteText = await res.text();
  } catch (e) {
    console.error(`Could not read the canonical engine-core manifest from ${url}: ${e.message}`);
    console.error("This is the source-of-truth comparison; a network failure fails the check. Re-run if the fetch was transient.");
    process.exit(1);
  }

  let remote;
  try {
    remote = JSON.parse(remoteText);
  } catch {
    console.error(`The canonical manifest at ${url} is not valid JSON.`);
    process.exit(1);
  }

  const problems = manifestDiffs(local, remote);
  if (problems.length) {
    console.error(`This repo's crest engine core has drifted from the canonical source (${repo}@${ref}):`);
    for (const p of problems) console.error(`  - ${p}`);
    console.error("\nThe shared core must be byte-identical across damit, damit-desk and DWR_Plugins. To resync, copy the");
    console.error("core files and core-manifest.json from the source into src/lib/crest and scripts, then commit.");
    process.exit(1);
  }

  console.log(`Engine core matches the canonical source (${repo}@${ref}): engine ${local.engineVersion}, ${Object.keys(local.files ?? {}).length} files.`);
}

// Run only when invoked directly, so the test can import manifestDiffs without triggering the network fetch.
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main().catch((e) => {
    console.error(e);
    process.exit(1);
  });
}
