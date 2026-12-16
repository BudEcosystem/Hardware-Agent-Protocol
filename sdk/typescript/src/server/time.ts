/** Time helpers shared by the server runtime. Wall-clock times are for display; durations use the monotonic clock. */
import { randomBytes } from "node:crypto";
import { performance } from "node:perf_hooks";

/** ISO-8601 UTC with millisecond precision (`2026-11-13T09:30:05.004Z`). */
export function iso(ms: number): string {
  return new Date(ms).toISOString();
}

/** Milliseconds on the monotonic clock (never steps backwards; BHMS-LSE-006, BHMS-OBS-003). */
export function mono(): number {
  return performance.now();
}

/** A server-minted identifier (BHMS-LIF-031): time-ordered and unguessable. */
export function newId(prefix: string): string {
  return `${prefix}-${Date.now().toString(16)}${randomBytes(5).toString("hex")}`;
}

export interface LongTimer {
  clear(): void;
}

const MAX_TIMEOUT_MS = 2_147_483_647;

/** Schedule `fn` after `delayMs`, chunking beyond Node's 32-bit `setTimeout` limit so >24.8-day delays never fire immediately. */
export function setLongTimeout(fn: () => void, delayMs: number, unref = true): LongTimer {
  let active = true;
  let timer: NodeJS.Timeout | undefined;
  const target = mono() + Math.max(0, Number.isFinite(delayMs) ? delayMs : 0);
  const arm = (): void => {
    if (!active) return;
    const rem = Math.max(0, target - mono());
    if (rem <= MAX_TIMEOUT_MS) {
      timer = setTimeout(() => {
        if (!active) return;
        active = false;
        fn();
      }, rem);
    } else {
      timer = setTimeout(arm, MAX_TIMEOUT_MS);
    }
    if (unref) timer.unref();
  };
  arm();
  return {
    clear(): void {
      active = false;
      if (timer) {
        clearTimeout(timer);
        timer = undefined;
      }
    },
  };
}

export const sleep = (ms: number, signal?: AbortSignal): Promise<void> =>
  new Promise((resolve) => {
    if (signal?.aborted) { resolve(); return; }
    const t = setTimeout(done, ms);
    function done(): void {
      clearTimeout(t);
      signal?.removeEventListener("abort", done);
      resolve();
    }
    signal?.addEventListener("abort", done, { once: true });
  });
