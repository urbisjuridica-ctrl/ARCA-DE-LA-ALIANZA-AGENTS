import test from "node:test";
import assert from "node:assert/strict";
import { validateA2aAgentCard, parseA2aChallenge, verifyAer1Draft26Receipt } from "../src/verifier.mjs";

test("A2A v0.3.0 card and challenge parser parity", () => {
  assert.equal(validateA2aAgentCard({ name: "A", description: "D", url: "https://x.test", version: "1", protocolVersion: "0.3.0", capabilities: {}, defaultInputModes: ["text/plain"], defaultOutputModes: ["text/plain"], skills: [{ id: "s", name: "S", description: "D", tags: ["t"] }] }).valid, true);
  assert.equal(validateA2aAgentCard({ protocolVersion: "0.2.0" }).valid, false);
  assert.equal(parseA2aChallenge({ parts: [{ kind: "text", text: "ARIA-HELLO:tok-123456" }] }).valid, false);
  assert.equal(parseA2aChallenge({ parts: [{ kind: "text", text: "challenge:tok-123456" }] }).challenge, "tok-123456");
});
