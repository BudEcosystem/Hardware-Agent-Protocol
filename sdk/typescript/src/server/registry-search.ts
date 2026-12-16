import { createHmac, randomBytes } from "node:crypto";
import { setImmediate } from "node:timers/promises";
import { BhmsError } from "../errors.js";
import { validateDef } from "../schema.js";
import type { Principal } from "./authority.js";
import type { StoredProgram } from "./store.js";
import { wordScore } from "./word-score.js";

/** A cursor is valid only in this append-only registry, for this principal and exact text. */
export class RegistrySearch {
  private readonly secret = randomBytes(32);

  async search(owner: Principal, params: Record<string, unknown>, programs: ReadonlyMap<string, StoredProgram>,
               maxPageSize: number): Promise<Record<string, unknown>> {
    if (!owner.canRead) throw new BhmsError("UNAUTHORIZED", "registry search needs the read scope", {
      hint: "Ask the operator for read access to the registry.",
    });
    validateDef("ProgramsSearchParams", params);
    const text = params.text as string;
    const limit = Math.min((params.limit as number | undefined) ?? 100, maxPageSize);
    const sign = (boundary: number, position: string) => {
      const mac = createHmac("sha256", this.secret).update(JSON.stringify([owner.id, text, boundary, position]));
      return "q." + boundary + "." + position + "." + mac.digest("hex").slice(0, 32);
    };
    let boundary = programs.size, after = "";
    if (params.cursor !== undefined) {
      const match = /^q\.([0-9]{1,19})\.([0-9]{3}[a-f0-9]{64})\.[a-f0-9]{32}$/.exec(params.cursor as string);
      if (!match || params.cursor !== sign(Number(match[1]), match[2])) {
        throw new BhmsError("INVALID_ARGUMENT", "invalid or foreign registry search cursor", {
          field: "cursor", hint: "Restart the search without a cursor, then use nextCursor with the same text.",
        });
      }
      boundary = Number(match[1]);
      after = match[2];
    }
    // Map insertion order fixes membership at page one. Only retain the top page plus one lookahead.
    const best: { rank: string; info: Record<string, unknown> }[] = [];
    const trim = () => {
      best.sort((a, b) => a.rank < b.rank ? -1 : a.rank > b.rank ? 1 : 0);
      if (best.length > limit + 1) best.length = limit + 1;
    };
    let processed = 0;
    for (const { info, digest } of programs.values()) {
      const score = wordScore(text, [info.name as string, info.description as string]);
      if (score) {
        const rank = String(200 - score).padStart(3, "0") + digest.slice(7);
        if (rank > after) best.push({ rank, info });
      }
      if (++processed >= boundary) break;
      if (processed % 32 === 0) {
        if (best.length > limit + 1) trim();
        await setImmediate();
      }
    }
    trim();
    return { resultType: "complete", programs: best.slice(0, limit).map(r => r.info),
      ...(best.length > limit ? { nextCursor: sign(boundary, best[limit - 1].rank) } : {}) };
  }
}
