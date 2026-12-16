/** A read-only alternative to re-submitting a command after a lost acknowledgement. */
import type { Operation } from "./generated/types.js";
import { BhmsError } from "./errors.js";

export const LOOKUP_EXTENSION = "io.bhms/operations.v1";
export const LOOKUP_METHOD = LOOKUP_EXTENSION + "/lookup";
export const JOURNAL_METHODS = new Set(["actions/invoke", "programs/run", "operations/get", "operations/wait",
  "operations/cancel", "operations/resolve"]);
const fields = new Set(["_meta", "principalId", "serverName", "epoch", "operationKey", "requestDigest"]);

function checkIdentity(value: unknown, name: string, epoch: string, principal: string): void {
  const pin = value as Record<string, unknown> | undefined;
  if (!principal || pin?.principalId !== principal) {
    throw new BhmsError("UNAUTHORIZED", "the original journal principal is required", { field: "principalId" });
  }
  if (pin.serverName !== name || pin.epoch !== epoch) {
    throw new BhmsError("STALE", "the journal identity changed", { hint: "check the original server before acting" });
  }
}

export function checkJournal(method: string, meta: Record<string, unknown>, name: string, epoch: string, principal: string) {
  if (JOURNAL_METHODS.has(method) && Object.hasOwn(meta, LOOKUP_EXTENSION)) {
    checkIdentity(meta[LOOKUP_EXTENSION], name, epoch, principal);
  }
}

export function lookupOperation(params: Record<string, unknown>, name: string, epoch: string, principal: string,
                                read: (key: string) => Operation | undefined): Record<string, unknown> {
  const { operationKey, requestDigest } = params;
  if (Object.keys(params).some((key) => !fields.has(key))) {
    throw new BhmsError("INVALID_ARGUMENT", "unexpected lookup parameter");
  }
  if (typeof operationKey !== "string" || !/^[A-Za-z0-9._:~-]{1,128}$/.test(operationKey)) {
    throw new BhmsError("INVALID_ARGUMENT", "invalid operation key", { field: "operationKey" });
  }
  if ("requestDigest" in params && (typeof requestDigest !== "string" || !/^sha256:[0-9a-f]{64}$/.test(requestDigest))) {
    throw new BhmsError("INVALID_ARGUMENT", "invalid intent digest", { field: "requestDigest" });
  }
  checkIdentity(params, name, epoch, principal);
  const operation = read(operationKey);
  if (operation && requestDigest && operation.requestDigest !== requestDigest) {
    throw new BhmsError("KEY_CONFLICT", "the key names another intent", { field: "operationKey", operationId: operation.operationId,
      hint: "inspect the original operation before acting" });
  }
  return operation ? { resultType: "complete", found: true, operation } : { resultType: "complete", found: false };
}
