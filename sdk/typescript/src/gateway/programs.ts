/** Adapt the public, namespaced catalog to the same static program validator used by device servers. */
import { BhmsError } from "../errors.js";
import type { Principal } from "../server/authority.js";
import { Device } from "../server/device.js";
import { DEFAULT_PROGRAM_LIMITS, Validator, type Plan } from "../server/programs.js";
import type { DeviceDescription } from "../generated/types.js";
import { servedDescription, type GatewayCatalog } from "./catalog.js";

export function planProgram(catalog: GatewayCatalog, owner: Principal, program: Record<string, unknown>, durable: boolean): Plan {
  if (program.resumable === true && !durable) {
    throw new BhmsError("UNSUPPORTED", "this gateway cannot resume a program after restart", { field: "program.resumable" });
  }
  const cache = new Map<string, Device>();
  return new Validator({
    programLimits: DEFAULT_PROGRAM_LIMITS,
    topology: () => catalog.topology(),
    descriptionDigest: (principal, id) => servedDescription(catalog.resolveDevice(id), principal).digest,
    visibleDevice: (principal, id, field) => {
      if (!principal.canRead) throw new BhmsError("UNKNOWN_DEVICE", "unknown device", { field });
      const known = cache.get(id);
      if (known) return known;
      const entry = catalog.get(id);
      if (entry && program.resumable === true && !entry.upstream.recoveryId) {
        throw new BhmsError("UNSUPPORTED", "recovery needs an authenticated upstream with retained events", { field });
      }
      const desc = entry?.description;
      if (!desc) throw new BhmsError("UNKNOWN_DEVICE", "unknown device", { field, hint: "choose a device from devices/list" });
      const device = catalogDevice(desc);
      cache.set(id, device);
      return device;
    },
    observations: {
      spec: (dev, prop, field) => {
        const found = dev.properties.get(prop);
        if (!found) throw new BhmsError("INVALID_ARGUMENT", `unknown property ${prop}`, { field, hint: `select a property from ${[...dev.properties.keys()].sort().join(", ")}` });
        return found;
      },
    },
  }, owner, program).run();
}

export function catalogDevice(desc: DeviceDescription): Device {
  const id = desc.deviceId;
  const device = new Device(undefined, id, { resources: desc.resources, capabilities: desc.capabilities });
  for (const [name, prop] of Object.entries(desc.properties)) {
    device.property(name, { ...prop, schema: typeof prop.schema === "boolean" ? {} : prop.schema });
  }
  for (const [name, spec] of Object.entries(desc.actions)) {
    const { requiresFresh, output, ...options } = spec;
    device.action(name, { ...options, ...(typeof output === "object" ? { output } : {}) }, () => { throw new Error("validation-only device"); });
  }
  return device;
}
