#!/usr/bin/env node
import {
  DeviceServer,
  PolicyTable,
  gatewayPolicy,
  range,
  tokenDigest,
  httpOctetGetBlob,
} from "../../../sdk/typescript/dist/src/index.js";

function parseArgs(argv) {
  const out = { url: "stdio", stateDir: process.env.BHMS_STATE_DIR, memory: false, token: process.env.BHMS_TOKEN };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--state-dir" && i + 1 < argv.length) out.stateDir = argv[++i];
    else if (a === "--memory") out.memory = true;
    else if (a === "--token" && i + 1 < argv.length) out.token = argv[++i];
    else if (!a.startsWith("-")) out.url = a;
  }
  return out;
}

const args = parseArgs(process.argv.slice(2));
const principals = {};
if (args.token) {
  principals["gw-token"] = { tokens: [tokenDigest(args.token)], scopes: ["admin"], gateway: true };
}
const policyTable = args.token ? new PolicyTable({ principals }) : undefined;

const srv = new DeviceServer("lab-cell-carousel", {
  ...(args.memory ? { store: "memory" } : args.stateDir ? { stateDir: args.stateDir } : { store: "memory" }),
  policy: policyTable ? (peer) => (peer.kind === "ws" || peer.kind === "tcp" ? policyTable.principalFor(peer) : gatewayPolicy(peer)) : gatewayPolicy,
  leaseMinTtlMs: 50,
});

let currentSlot = 1;
let holdEvents = 0;
let stopEvents = 0;

const carousel = srv.device("carousel-1", {
  name: "Sample Carousel",
  description: "TypeScript-driven 6-slot rotary sample tray with hold-on-lease-loss.",
  capabilities: ["io.bhms.sample.carousel.v1"],
  tags: ["carousel", "sample-handling"],
  resources: ["carousel-1/rotor"],
});

carousel.reportAlive();
carousel.stream("tray_events", { mediaType: "application/json", description: "Tray indexing frames" });

carousel.property("slot", { unit: "1", schema: range(1, 6, "1", { integer: true }), evidence: "measured" }, () => currentSlot);
carousel.property("holds", { unit: "1", schema: range(0, 1_000_000, "1", { integer: true }), evidence: "reported" }, () => holdEvents);
carousel.property("stops", { unit: "1", schema: range(0, 1_000_000, "1", { integer: true }), evidence: "reported" }, () => stopEvents);

carousel.action(
  "rotate",
  {
    effect: "reversible",
    idempotency: "absolute",
    cancel: "supported",
    completionEvidence: "measured",
    verifiedBy: ["slot"],
    maxDurationMs: 15_000,
    requiresLease: true,
    resources: ["carousel-1/rotor"],
    onLeaseLoss: "hold",
    description: "Index rotary sample carousel to target slot (1..6).",
    input: {
      slot: range(1, 6, "1", { integer: true }),
      duration_ms: range(1, 10_000, "ms", { integer: true }),
    },
    optional: ["duration_ms"],
    output: { slot: "1", duration_ms: "ms" },
  },
  async (ctx, params) => {
    const target = Number(params.slot);
    const dur = Number(params.duration_ms ?? 25);
    const steps = Math.max(1, Math.ceil(dur / 5));
    for (let i = 0; i < steps; i++) {
      if (ctx.cancelled.aborted) {
        throw new Error("rotation canceled");
      }
      await new Promise((r) => setTimeout(r, 5));
    }
    currentSlot = target;
    carousel.pushFrame("tray_events", Buffer.from(JSON.stringify({ slot: currentSlot })), {
      mediaType: "application/json",
    });
    return { slot: currentSlot, duration_ms: dur };
  }
);

carousel.onStop({ evidence: "measured", maxDurationMs: 2000 }, async () => {
  stopEvents += 1;
});

carousel.onHold(async () => {
  holdEvents += 1;
});

// Touch unused import check for bundler clarity
void httpOctetGetBlob;

const addr = await srv.run(args.url);
if (addr) {
  process.stderr.write(`CAROUSEL_LISTENING ${addr}\n`);
}
for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    void srv.close().then(() => process.exit(0));
  });
}
