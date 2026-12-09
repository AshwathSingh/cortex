import type { FlagSeverity, WorkspaceFlag } from "@/lib/api-types";

/**
 * T-31.1: which graph nodes carry a flag that is still awaiting review.
 *
 * Keyed by the same node key the canvas uses (`Issue:42`), so the canvas can
 * look a node up while it draws. A reviewed flag is not a warning any more,
 * and an item that has left the graph has no node to mark.
 */

export type FlagMarker = {
  /** The most serious open flag on this node. */
  severity: FlagSeverity;
  flags: WorkspaceFlag[];
};

const ORDER: Record<FlagSeverity, number> = { HIGH: 0, MEDIUM: 1, LOW: 2 };

export function flagMarkers(flags: readonly WorkspaceFlag[]): Map<string, FlagMarker> {
  const markers = new Map<string, FlagMarker>();
  for (const flag of flags) {
    if (flag.review) continue;
    for (const target of flag.targets) {
      if (target.present === false) continue;
      const existing = markers.get(target.key);
      if (!existing) {
        markers.set(target.key, { severity: flag.severity, flags: [flag] });
        continue;
      }
      existing.flags.push(flag);
      if (ORDER[flag.severity] < ORDER[existing.severity]) existing.severity = flag.severity;
    }
  }
  return markers;
}
