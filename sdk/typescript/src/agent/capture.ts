/** One bounded snapshot from a live source. Never project nested frame metadata as an image. */
import { createHash } from "node:crypto";
import { BhmsError } from "../errors.js";
import type { Client } from "../client.js";
import type { AgentToolResult, AgentToolSpec } from "./index.js";

export const CAPTURE_TOOL: AgentToolSpec = {
  name: "bhms_capture_frame",
  description: "Open a device stream, capture one latest frame (projecting image frames visually), and close the stream.",
  inputSchema: {
    type: "object", additionalProperties: false, required: ["device_id", "stream"],
    properties: {
      device_id: { type: "string", minLength: 1, description: "Device ID exposing the stream." },
      stream: { type: "string", minLength: 1, description: "Stream source name from devices/describe." },
      timeout_ms: { type: "integer", minimum: 100, maximum: 30000,
        description: "How long to wait for the next frame in milliseconds." },
    },
  },
};

export async function captureFrame(client: Client, args: Record<string, unknown>, imageBudget: number): Promise<AgentToolResult> {
  const device = args.device_id as string, source = args.stream as string;
  const timeoutMs = (args.timeout_ms as number | undefined) ?? 2000;
  const { stream } = await client.streamsOpen(device, source, {
    delivery: "inline-base64", maxBuffered: 1, dropPolicy: "drop-oldest", closeOnDisconnect: client.supportsStreamCleanup,
  });
  if (stream.deviceId !== device || stream.source !== source) {
    throw new BhmsError("INTERNAL", "stream opened on a different producer");
  }
  try {
    if (stream.delivery !== "inline-base64") throw new BhmsError("UNSUPPORTED", "capture requires inline frames");
    const { frames, dropped } = await client.streamsPull(stream.streamId, { maxFrames: 1, timeoutMs });
    if (!frames.length) throw new BhmsError("DEADLINE_EXCEEDED", "no frame arrived", { field: "timeout_ms", retry: "backoff" });
    const [frame] = frames;
    if (frames.length !== 1 || frame.deviceId !== device || frame.source !== source || frame.streamId !== stream.streamId ||
        frame.delivery !== "inline-base64" || typeof frame.dataBase64 !== "string") {
      throw new BhmsError("INTERNAL", "unexpected frame producer or delivery");
    }
    const raw = Buffer.from(frame.dataBase64, "base64");
    if (raw.length !== frame.byteLength || raw.toString("base64") !== frame.dataBase64 ||
        "sha256:" + createHash("sha256").update(raw).digest("hex") !== frame.digest) {
      throw new BhmsError("INTERNAL", "frame integrity check failed");
    }
    const text = `captured ${device}/${source} frame #${frame.sequence} (${frame.mediaType}, ${raw.length} B)`;
    const result: AgentToolResult = { content: [{ type: "text", text }], structuredContent: { frame, dropped } };
    if (frame.mediaType.toLowerCase().startsWith("image/") && raw.length && Number.isSafeInteger(imageBudget)
        && raw.length <= imageBudget) {
      result.content.push({ type: "image", mimeType: frame.mediaType, data: frame.dataBase64 });
    }
    return result;
  } finally {
    await client.streamsClose(stream.streamId);
  }
}
