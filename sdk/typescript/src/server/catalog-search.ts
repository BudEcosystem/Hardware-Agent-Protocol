import { createHmac, randomBytes } from "node:crypto";
import { setImmediate } from "node:timers/promises";
import { canonical } from "../canonical.js";
import { BhmsError } from "../errors.js";
import type { DeviceSummary, DevicesListFilter } from "../generated/types.js";
import { validateDef } from "../schema.js";
import type { Principal } from "./authority.js";
import { summaryMatches, textScore } from "./word-score.js";

/** Rank the visible catalog before paging. A changed set of matches invalidates an old position. */
export class CatalogSearch {
  private readonly secret = randomBytes(32);

  async search<T>(owner: Principal, params: Record<string, unknown>, max: number,
                  entries: () => readonly T[], summary: (entry: T) => DeviceSummary): Promise<Record<string, unknown>> {
    validateDef("DevicesListParams", params);
    const filters = params.filter as DevicesListFilter | undefined;
    if (filters?.text === undefined) throw new BhmsError("INVALID_ARGUMENT", "catalog search requires filter.text", {
      field: "filter.text", hint: "Supply filter.text or use devices/list for an unranked page.",
    });
    const { text, ...rest } = filters;
    const limit = Math.min((params.limit as number | undefined) ?? 100, max);
    const mac = createHmac("sha256", this.secret).update(canonical([owner.id, filters]));
    const matches: { score: number; info: DeviceSummary }[] = [];
    if (owner.canRead) {
      const rows = entries();
      for (let i = 0; i < rows.length; i++) {
        if (i && i % 64 === 0) await setImmediate();
        const info = summary(rows[i]);
        if (!summaryMatches(rest, info, info.status)) continue;
        const score = textScore(text, info);
        if (score > 0) {
          mac.update("\n" + score + ":" + info.digest + ":" + info.deviceId);
          matches.push({ score, info });
        }
      }
    }
    // Entries arrive in code-point ID order. Stable sort preserves that order on ties.
    matches.sort((a, b) => b.score - a.score);
    const key = mac.digest();
    const sign = (start: number) => "c." + start + "." +
      createHmac("sha256", key).update(String(start)).digest("hex").slice(0, 32);
    let start = 0;
    if (params.cursor !== undefined) {
      const match = /^c\.([1-9][0-9]{0,15})\.[a-f0-9]{32}$/.exec(params.cursor as string);
      if (!match || params.cursor !== sign(Number(match[1]))) {
        throw new BhmsError("INVALID_ARGUMENT", "invalid or outdated catalog cursor", {
          field: "cursor", hint: "Restart without a cursor and keep the same filters on subsequent pages.",
        });
      }
      start = Number(match[1]);
    }
    return { resultType: "complete", devices: matches.slice(start, start + limit).map(m => m.info),
      ...(start + limit < matches.length ? { nextCursor: sign(start + limit) } : {}) };
  }
}
