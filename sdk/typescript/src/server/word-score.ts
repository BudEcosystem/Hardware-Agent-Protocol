import type { DevicesListFilter } from "../generated/types.js";

/**
 * How many words of `text` occur, ignoring case, in one of the strings of `haystack` (the word search of BHMS-DEV-013): the
 * text is split at whitespace; one-character words are dropped when a longer word is present.
 */
export function wordScore(text: string, haystack: readonly string[]): number {
  let words = [...new Set(text.toLowerCase().split(/\s+/).filter(Boolean))];
  if (words.some((w) => [...w].length > 1)) words = words.filter((w) => [...w].length > 1);
  const folded = haystack.map((h) => h.toLowerCase());
  return words.filter((w) => folded.some((h) => h.includes(w))).length;
}

function capabilityMatches(pattern: string, caps: readonly string[]): boolean {
  if (pattern === "*") return true;
  return pattern.endsWith(".*") ? caps.some((c) => c.startsWith(pattern.slice(0, -1))) : caps.includes(pattern);
}

/**
 * How many words of a `devices/list` `text` filter a device matches (§4.2, BHMS-DEV-013): {@link wordScore} over the device's
 * id, name, summary, tags and capability ids. A device passes the filter when at least one word matches (any-word, OR); the
 * count lets a client list the best match first.
 */
export function textScore(text: string, s: { deviceId: string; name: string; summary: string; tags: readonly string[]; capabilities: readonly string[] }): number {
  return wordScore(text, [s.deviceId, s.name, s.summary, ...s.tags, ...s.capabilities]);
}

/** Whether a `DeviceSummary` satisfies a `devices/list` filter (BHMS §4.2: capability, tag, status, free text; AND). */
export function summaryMatches(f: DevicesListFilter | undefined, s: { deviceId: string; capabilities: string[]; tags: string[]; name: string; summary: string }, status: string): boolean {
  if (!f) return true;
  if (f.capability !== undefined && !capabilityMatches(f.capability, s.capabilities)) return false;
  if (f.tag !== undefined && !s.tags.includes(f.tag)) return false;
  if (f.status !== undefined && f.status !== status) return false;
  return f.text === undefined || textScore(f.text, s) > 0;
}
