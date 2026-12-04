import { cachedVertconShiftFt } from "./vertcon_nd.ts";
import { CREST_VERSION } from "./version.ts";

/**
 * The per-app engine settings the shared crest core reads — the only jurisdiction/product values that differ
 * between DamIT Desk, Crest, and the DWR plugin. This file is NOT part of the shared core fileset
 * (scripts/core-manifest.json); each app ships its own. The core imports `engineConfig` and nothing else from here,
 * so the core files stay byte-identical across repos while the datum grid, caveat wording, and product name vary.
 *
 * Crest ships the ND VERTCON grid only (vertcon_nd.ts), so there is no US-wide cache to fall back from.
 */
export type EngineConfig = {
  /** VERTCON datum shift at a point, in feet; null when no grid covers it. Crest: ND grid only. */
  vertconShiftFt: (lon: number, lat: number) => number | null;
  /** The "not a classification of record" caveat the desk screen adds to its reasons. */
  disclaimerLine: string;
  /** Product name stamped on exports (the flood-strip footer): "DamIT Desk" | "Crest". */
  productName: string;
  /** The build-version string exports carry (version.ts CREST_VERSION), e.g. "0.1.2+abc1234". */
  buildVersion: string;
};

export const engineConfig: EngineConfig = {
  vertconShiftFt: cachedVertconShiftFt,
  disclaimerLine:
    "This is a desk screen on a schematic valley. It is not an ND Dam Safety classification of record.",
  productName: "Crest",
  buildVersion: CREST_VERSION,
};
