/** Top-level BHMS-DEV-035 measurement indicators. Absence differs from a reported unknown quality. */
export function measurementQuality(result: unknown): string | undefined {
  if (!result || typeof result !== "object" || Array.isArray(result)) return;
  const data = result as Record<string, unknown>;
  let quality: string | undefined;
  if (Object.hasOwn(data, "quality")) {
    const value = data.quality;
    if (value !== "valid" && value !== "invalid" && value !== "stale" && value !== "unknown") return "malformed";
    quality = value;
  }
  if (Object.hasOwn(data, "valid")) {
    const valid = data.valid;
    if (typeof valid !== "boolean") return "malformed";
    if (quality === undefined) return valid ? "valid" : "invalid";
    if (valid !== (quality === "valid")) return "conflicting";
  }
  return quality;
}
