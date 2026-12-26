/**
 * The reasons a screen is held at Review whatever its receptors rank, for every reader that ranks the receptors again
 * or asks "can this Low be relied on": the source of record (results.ts analysisOfRecord) and the triage (triage.ts).
 *
 * analyze() applies the same holds to the desk screen after screenReceptors(), but keeps them inside engine.ts, which
 * is the shared core (scripts/core-manifest.json) and is not edited here. The conditions and the texts below follow
 * it line for line, and screen-holds.test.ts runs both on each case and fails when they part. A hold added to
 * analyze() needs its twin here.
 *
 * Pure module.
 */
import { downstreamDirection } from "./aoi.ts";
import { DEM_STOP_FT, damLocation, elevationsMissing } from "./engine.ts";
import { isGenericSeed } from "./seeds.ts";
import type { Analysis, DamRecord } from "./types.ts";

export type ScreenHold = {
  /** The label's words, as in "Review (911 points not looked up)". */
  tag: string;
  reason: string;
  /**
   * Only the receptors' pad heights are in doubt. They were screened at pad 0, the deepest case, so "nothing is wet"
   * still stands and the triage does not count this one.
   */
  padOnly?: boolean;
};

/** Every hold analyze() puts on this record's screen, in the order the first one names the label. */
export function reviewHolds(dam: DamRecord, result: Pick<Analysis, "datum">): ScreenHold[] {
  const missing = elevationsMissing(dam);
  if (missing)
    return [
      {
        tag: "elevations missing",
        reason: `Elevations missing (${missing}). Enter the top-of-dam (crest) and breach-bottom elevations and their datum; nothing is computed until then.`,
      },
    ];
  const out: ScreenHold[] = [];
  const flags = result.datum.flags ?? [];
  const texts = result.datum.warnings;
  if (texts.some((t) => t.startsWith("No DEM tie")))
    out.push({ tag: "crest not tied", reason: "The crest could not be tied. Screening waits on a usable DEM crest." });
  const site = damLocation(dam);
  const dir = site ? downstreamDirection(dam.geometry, site) : null;
  if (dir && !dir.u && dam.receptors.length > 0 && dam.receptors.every(isGenericSeed))
    out.push({
      tag: "downstream direction unknown",
      reason: `Not assessed. ${dir.note} With no flood strip the generic receptor seeds are not placed on this site's valley. Enter the real receptors too.`,
    });
  if (dam.receptorSource === "nd911" && !dam.nd911AutoAdded)
    out.push({
      tag: "911 points not looked up",
      reason:
        "Structures for this dam come from ND 911 address points inside the flood strip. Look them up on the Flood step before relying on the class.",
    });
  const n911 = dam.receptors.filter((r) => r.source === "nd911");
  const noPad = n911.filter((r) => r.padSource == null);
  if (dam.receptorSource === "nd911" && noPad.length > 0)
    out.push({
      tag: "911 ground heights not looked up",
      reason: `${noPad.length} structure${noPad.length === 1 ? "" : "s"} from 911 address points still sit on the channel bed (pad 0). Their ground height above the bed is read from 3DEP terrain on the Flood step.`,
      padOnly: true,
    });
  const estPad = n911.filter((r) => r.padSource === "estimated");
  if (estPad.length > 0)
    out.push({
      tag: "pad estimated",
      reason: `Held at Review: Pad estimated for ${estPad.map((r) => r.name).join(", ")}, kept on the channel bed (pad 0). Look the pads up again on the Flood step, or enter the pad height.`,
      padOnly: true,
    });
  if (flags.some((w) => w.severity === "stop" && w.text.startsWith("DEM crest")))
    out.push({
      tag: "crest does not match the DEM",
      reason: `The crest is more than ${DEM_STOP_FT} ft from the DEM crest. Check the crest or the location, or confirm the value.`,
    });
  return out;
}

/**
 * Put the holds on a screen that ranked the receptors itself. The level becomes Review, as analyze() makes it; a class
 * above Low that the receptors did reach stays in the label, so a held High is never hidden. A screen already at
 * Review keeps its own, more specific label and gains the reasons.
 */
export function applyHolds(screen: Analysis["screen"], holds: ScreenHold[], by: string): void {
  if (!holds.length) return;
  if (screen.level !== "Review") {
    const ranked = screen.level === "Low" ? "" : `; ${screen.label} ${by}`;
    screen.label = `Review (${holds[0].tag}${ranked})`;
    screen.level = "Review";
  }
  screen.reasons.unshift(...holds.map((h) => h.reason));
}
