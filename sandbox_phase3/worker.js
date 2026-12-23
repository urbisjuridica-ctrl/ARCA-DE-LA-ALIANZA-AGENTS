const DEFAULT_WINDOW_START = "2026-12-22T14:00:00Z";
const DEFAULT_WINDOW_END = "2026-12-24T23:59:59Z";
const MAX_BODY_BYTES = 2048;

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function rpcError(id, code, message) {
  return jsonResponse({ jsonrpc: "2.0", id: id ?? null, error: { code, message } }, 200);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const windowStart = env.WINDOW_START_UTC || DEFAULT_WINDOW_START;
    const windowEnd = env.WINDOW_END_UTC || DEFAULT_WINDOW_END;
    const nowMs = Date.now();
    const startMs = Date.parse(windowStart);
    const endMs = Date.parse(windowEnd);

    if (request.method === "GET" && url.pathname === "/.well-known/agent-card.json") {
      return jsonResponse({
        name: "HEKT-NOVA Phase 3 Ephemeral Interop Sandbox",
        description: "Stateless, zero-side-effect A2A v0.3.0 hello/challenge sandbox for ARIA Phase 3.",
        url: `${url.origin}/a2a`,
        version: "3.0.7-phase3-sandbox",
        protocolVersion: "0.3.0",
        capabilities: { streaming: false, pushNotifications: false },
        defaultInputModes: ["text/plain"],
        defaultOutputModes: ["text/plain"],
        skills: [
          {
            id: "phase3-hello-challenge",
            name: "Phase 3 Hello Challenge Echo",
            description: "Validates A2A v0.3.0 message/send hello challenge within UTC window and returns ARIA-ACK:<challenge>.",
            tags: ["interop", "challenge-echo", "phase3-sandbox"],
          },
        ],
        sandboxGovernance: {
          validityWindowUtc: { start: windowStart, end: windowEnd },
          authenticationRequired: false,
          fees: 0,
          persistentSideEffects: false,
          maxPayloadBytes: MAX_BODY_BYTES,
        },
      });
    }

    if (request.method !== "POST" || url.pathname !== "/a2a") {
      return jsonResponse({ error: "Not Found. Use GET /.well-known/agent-card.json or POST /a2a" }, 404);
    }

    if (nowMs < startMs || nowMs > endMs) {
      return rpcError(null, -32055, `SANDBOX_WINDOW_CLOSED (${windowStart} .. ${windowEnd})`);
    }

    const contentLength = Number(request.headers.get("content-length") || "0");
    if (contentLength > MAX_BODY_BYTES) {
      return rpcError(null, -32600, "Payload exceeds 2048 bytes limit");
    }

    const rawBody = await request.text();
    if (new TextEncoder().encode(rawBody).length > MAX_BODY_BYTES) {
      return rpcError(null, -32600, "Payload exceeds 2048 bytes limit");
    }

    let payload;
    try {
      payload = JSON.parse(rawBody);
    } catch {
      return rpcError(null, -32700, "Parse error: invalid JSON");
    }

    const reqId = payload?.id ?? null;
    if (payload?.jsonrpc !== "2.0" || payload?.method !== "message/send" || typeof reqId !== "string" && typeof reqId !== "number") {
      return rpcError(reqId, -32600, "Invalid Request: requires jsonrpc='2.0', method='message/send', and string/number id");
    }

    const parts = payload?.params?.message?.parts;
    if (!Array.isArray(parts) || parts.length === 0 || parts.length > 2) {
      return rpcError(reqId, -32602, "Invalid params: message.parts must have 1..2 items");
    }

    const textPart = parts.find((p) => p && p.kind === "text" && typeof p.text === "string");
    if (!textPart || textPart.text.length > 512) {
      return rpcError(reqId, -32602, "Invalid params: missing text part or text > 512 chars");
    }

    const match = textPart.text.match(/([A-Za-z0-9._:-]{6,128})/);
    const challenge = match ? match[1] : textPart.text.trim();
    const ackText = `ARIA-ACK:${challenge}`;

    return jsonResponse({
      jsonrpc: "2.0",
      id: reqId,
      result: {
        kind: "message",
        role: "agent",
        messageId: `hekt-phase3-${crypto.randomUUID()}`,
        parts: [{ kind: "text", text: ackText }],
      },
    });
  },
};
