import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { present } from "../src/agent/render.js";
import { digest } from "../src/canonical.js";
import { validateDef } from "../src/index.js";
import { REPO_ROOT } from "./paths.js";

test("a native Compact selector exposes both readback checks to the tool host", () => {
  const raw = JSON.parse(readFileSync(join(REPO_ROOT, "sdk/c/tests/host/filter.sidecar.json"), "utf8"));
  const description = { ...raw, digest: digest(raw) };
  validateDef("DeviceDescription", description);
  const result = present("bhms_describe", { device_id: "filter" }, { description });
  const block = result.content[1];
  assert.equal(block.type, "text");
  assert.match(block.text, /checks=observed=target±0\.5,locked=true/);
  const alternate = structuredClone(raw);
  alternate.actions.tune.compact.checks[0].tolerance = 1;
  assert.notEqual(description.digest, digest(alternate));
});

test("Compact checks have one comparison target and a nonnegative tolerance", () => {
  validateDef("CompactCheck", { property: "observed", equals: 512.3, tolerance: 0 });
  validateDef("CompactCheck", { property: "locked", equals: false });
  for (const check of [
    { property: "locked" },
    { property: "locked", equals: null },
    { property: "locked", equals: true, tolerance: 0 },
    { property: "locked", equals: true, argument: "state" },
    { property: "observed", argument: "target", tolerance: -0.1 },
    { property: "observed", argument: "target", tolerance: false },
    { property: "observed", equals: "target" },
    { property: "observed", argument: "target", extra: 0 },
  ]) assert.throws(() => validateDef("CompactCheck", check));
  assert.throws(() => validateDef("CompactActionLayout", { index: 1, args: [], result: [], checks: [] }));
});
