// Helpers for rendering a slot's `intent` safely in the UI.
//
// The backend serializes `intent` as JSON and the API may hand it back as a
// plain string (legacy / manual inserts), a structured object (the Director's
// plan, phase 2/3), or null. Rendering an object directly in JSX throws
// ("Objects are not valid as a React child"), so every surface that shows an
// intent must funnel through here.

import type { Intent, SlotIntent, WheelRole } from "./types";

export function isStructuredIntent(intent: Intent): intent is SlotIntent {
  return typeof intent === "object" && intent !== null;
}

/** A short, human-readable one-liner for an intent (or null if nothing to say). */
export function intentNote(intent: Intent): string | null {
  if (intent == null) return null;
  if (typeof intent === "string") return intent.trim() || null;
  // Structured: prefer an explicit note, else nothing (badges carry the detail).
  if (typeof intent.note === "string" && intent.note.trim()) {
    return intent.note.trim();
  }
  return null;
}

/** The resolved wheel role for a slot, if the Director recorded one. */
export function intentRole(intent: Intent): WheelRole | string | null {
  if (!isStructuredIntent(intent)) return null;
  return (intent.wheel_role as string) ?? (intent.wheel_position as string) ?? null;
}

export type InjectionKind = "tip" | "song" | "dedication" | "callback" | "bit";

export interface InjectionBadge {
  kind: InjectionKind;
  label: string;
}

function pickString(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v.trim() : null;
}

/**
 * Derive the small "what got injected here" badges for a slot's intent.
 * Empty array when the slot carries no injected content. Pure/defensive: any
 * shape (or none) yields a valid list.
 */
export function injectionBadges(intent: Intent): InjectionBadge[] {
  if (!isStructuredIntent(intent)) return [];
  const badges: InjectionBadge[] = [];

  // Tips folded into a talk slot.
  const tipIds = Array.isArray(intent.tip_ids) ? intent.tip_ids : [];
  if (tipIds.length > 0) {
    const topic = pickString(intent.note);
    badges.push({
      kind: "tip",
      label:
        tipIds.length === 1
          ? topic
            ? `tip: ${topic}`
            : "tip: 1 caller"
          : `tips: ${tipIds.length} callers`,
    });
  }

  // A song request bound to a music slot.
  const title = pickString(intent.track_title);
  const shoutout = pickString(intent.shoutout);
  const hasTrack =
    title != null ||
    intent.track_id != null ||
    intent.music_track_id != null ||
    intent.song_request_id != null ||
    intent.pending_track_job != null ||
    shoutout != null;
  if (hasTrack) {
    const generating = intent.pending_track_job != null && title == null;
    const songLabel = generating
      ? "song: generating…"
      : title
        ? `song: ${title}`
        : "song: request";
    badges.push({ kind: "song", label: songLabel });
    if (shoutout) {
      badges.push({ kind: "dedication", label: `dedication: ${shoutout}` });
    }
  }

  // Memory callbacks (owed shoutouts / remembered callers).
  const callbacks = Array.isArray(intent.callbacks) ? intent.callbacks : [];
  for (const cb of callbacks) {
    if (typeof cb === "string") {
      badges.push({ kind: "callback", label: `callback: ${cb}` });
      continue;
    }
    if (cb && typeof cb === "object") {
      const who =
        pickString(cb.caller) ?? pickString(cb.name) ?? pickString(cb.topic);
      if (who) badges.push({ kind: "callback", label: `callback: ${who}` });
    }
  }

  // A recurring bit due to land this lap.
  const bit = intent.recurring_bit;
  if (bit != null) {
    if (typeof bit === "string" && bit.trim()) {
      badges.push({ kind: "bit", label: `bit: ${bit.trim()}` });
    } else if (typeof bit === "object") {
      const desc =
        pickString(bit.bit) ??
        pickString(bit.description) ??
        pickString(bit.summary);
      if (desc) badges.push({ kind: "bit", label: `bit: ${desc}` });
    }
  }

  return badges;
}
