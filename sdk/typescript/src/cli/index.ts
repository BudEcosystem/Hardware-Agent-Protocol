#!/usr/bin/env node
/**
 * BHMS CLI runner (`bhms <discover|list|describe|read|invoke|stop|watch>`).
 */
import { pathToFileURL } from "node:url";
import { Client } from "../client.js";

export interface CliIo {
  out: (line: string) => void;
  err: (line: string) => void;
}

function parseFlags(argv: string[]): { url: string; token?: string; positionals: string[] } {
  let url = process.env.BHMS_URL ?? "stdio";
  let token = process.env.BHMS_TOKEN;
  const positionals: string[] = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if ((a === "--url" || a === "-u") && i + 1 < argv.length) { url = argv[++i]; continue; }
    if ((a === "--token" || a === "-t") && i + 1 < argv.length) { token = argv[++i]; continue; }
    positionals.push(a);
  }
  return { url, token, positionals };
}

export async function runCli(argv: string[], io: CliIo = { out: (l) => console.log(l), err: (l) => console.error(l) }): Promise<number> {
  const { url, token, positionals } = parseFlags(argv);
  const cmd = positionals[0];
  if (!cmd || cmd === "help" || cmd === "--help") {
    io.out("Usage: bhms [--url <target>] [--token <tok>] <discover|list|describe|read|invoke|dry-run|manual|lease|events|programs|pipe|stop|watch> ...");
    return 0;
  }
  const client = await Client.connect(url, token ? { token } : {});
  try {
    switch (cmd) {
      case "discover":
        io.out(JSON.stringify(client.discovered, null, 2));
        return 0;
      case "list":
        io.out(JSON.stringify(await client.devicesList(), null, 2));
        return 0;
      case "describe": {
        const deviceId = positionals[1];
        if (!deviceId) throw new Error("describe requires <deviceId>");
        io.out(JSON.stringify(await client.devicesDescribe(deviceId), null, 2));
        return 0;
      }
      case "read": {
        const [deviceId, property] = [positionals[1], positionals[2]];
        if (!deviceId || !property) throw new Error("read requires <deviceId> <property>");
        io.out(JSON.stringify(await client.propertiesRead(deviceId, property), null, 2));
        return 0;
      }
      case "invoke": {
        const [deviceId, action, jsonArgs] = [positionals[1], positionals[2], positionals[3]];
        if (!deviceId || !action) throw new Error("invoke requires <deviceId> <action> [jsonArgs]");
        const args = jsonArgs ? (JSON.parse(jsonArgs) as Record<string, unknown>) : {};
        io.out(JSON.stringify(await client.actionsInvoke(deviceId, action, args, { waitMs: 5000 }), null, 2));
        return 0;
      }
      case "dry-run": {
        const [deviceId, action, jsonArgs] = [positionals[1], positionals[2], positionals[3]];
        if (!deviceId || !action) throw new Error("dry-run requires <deviceId> <action> [jsonArgs]");
        const args = jsonArgs ? (JSON.parse(jsonArgs) as Record<string, unknown>) : {};
        io.out(JSON.stringify(await client.actionsDryRun(deviceId, action, args), null, 2));
        return 0;
      }
      case "manual": {
        const deviceId = positionals[1] === "-" ? undefined : positionals[1];
        const sections = positionals.slice(2);
        const res = sections.length > 0
          ? await client.manualsRead(sections, deviceId)
          : await client.manualsToc(deviceId);
        io.out(JSON.stringify(res, null, 2));
        return 0;
      }
      case "lease": {
        const op = positionals[1] ?? "list";
        if (op === "list") {
          io.out(JSON.stringify(await client.leasesList(), null, 2));
        } else if (op === "acquire") {
          const ttlMs = Number(positionals[2] ?? "5000");
          const resources = positionals.slice(3);
          io.out(JSON.stringify(await client.leasesAcquire(resources, ttlMs), null, 2));
        } else if (op === "release") {
          io.out(JSON.stringify(await client.leasesRelease(positionals[2]), null, 2));
        } else {
          throw new Error(`unknown lease op ${op}`);
        }
        return 0;
      }
      case "events": {
        const limit = positionals[1] ? Number(positionals[1]) : 20;
        io.out(JSON.stringify(await client.eventsRead({ limit }), null, 2));
        return 0;
      }
      case "programs": {
        io.out(JSON.stringify(await client.programsList(), null, 2));
        return 0;
      }
      case "pipe": {
        const [srcDev, srcStream, snkDev, snkStream] = [positionals[1], positionals[2], positionals[3], positionals[4]];
        if (!srcDev || !srcStream || !snkDev || !snkStream) throw new Error("pipe requires <srcDev> <srcStream> <sinkDev> <sinkStream>");
        io.out(JSON.stringify(await client.streamsPipe({ deviceId: srcDev, stream: srcStream }, { deviceId: snkDev, stream: snkStream }), null, 2));
        return 0;
      }
      case "stop": {
        const reason = positionals[1] ?? "cli stop";
        const deviceIds = positionals.slice(2);
        const res = await client.stop(reason, deviceIds.length > 0 ? { deviceIds, waitMs: 5000 } : { scope: "all", waitMs: 5000 });
        io.out(JSON.stringify(res, null, 2));
        return 0;
      }
      case "watch": {
        const [deviceId, property] = [positionals[1], positionals[2]];
        if (!deviceId || !property) throw new Error("watch requires <deviceId> <property>");
        const sub = await client.subscribe({ observations: [{ deviceId, property }] });
        for await (const ev of sub) {
          io.out(JSON.stringify(ev));
          break;
        }
        return 0;
      }
      default:
        io.err(`Unknown subcommand: ${cmd}`);
        return 2;
    }
  } catch (e) {
    io.err(e instanceof Error ? e.message : String(e));
    return 1;
  } finally {
    await client.close();
  }
}

const entry = process.argv[1];
if (entry && import.meta.url === pathToFileURL(entry).href) {
  runCli(process.argv.slice(2)).then((code) => {
    process.exitCode = code;
  });
}
