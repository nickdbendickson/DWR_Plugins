import type { ReceptorSeed } from "./types.ts";

/**
 * The generic valley seeds a sample or a new record starts with, before any surveyed receptor is added. Shared,
 * jurisdiction-free engine data: part of the core fileset (scripts/core-manifest.json), byte-identical across
 * every app. Lifted out of samples.ts so the engine imports it without reaching into an app-specific file.
 */
const VALLEY_PREFIXES = ["abs", "loc", "new"];
const VALLEY_KEYS = ["road-1", "farm", "barn", "road-2", "house"];

/** True for one of the generic valley seeds a sample or a new record starts with (not a surveyed receptor). */
export function isGenericSeed(r: Pick<ReceptorSeed, "id">): boolean {
  const i = r.id.indexOf("-");
  return i > 0 && VALLEY_PREFIXES.includes(r.id.slice(0, i)) && VALLEY_KEYS.includes(r.id.slice(i + 1));
}
