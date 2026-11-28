# A2A Extension Proposal: Fail-Closed Per-Task Cryptographic Attestation (`application/hekt-nova`)

- **Extension URI:** `https://w3id.org`
- **MIME Type:** `application/hekt-nova`
- **Status:** Draft Extension Specification & Reference Implementation
- **License:** MIT
- **Reference Repository:** `https://github.com/urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS`

---

## 1. Abstract & Motivation (OWASP Agentic ASI07)

The **Agent-to-Agent (A2A)** protocol standardizes agent discovery (`/.well-known/agent.json`) and task lifecycle transport (`tasks/send`, `tasks/get`). While transport-layer mechanisms (HTTPS/TLS, mTLS, OAuth 2.0) secure point-to-point connections between servers, A2A does not mandate a lightweight, standardized **end-to-end cryptographic seal** per individual task payload across multi-hop intermediaries, queues, or multi-agent orchestrators.

Without per-task cryptographic binding and replay protection, an intermediary or compromised hop can:
1. Replay a previously valid `tasks/send` payload within an active session.
2. Mutate task instructions or artifact bodies after initial authorization.
3. Forward a signed task intended for Agent A (`aud=agent-a`) to Agent B (`aud=agent-b`).

This proposal defines an **optional, backward-compatible A2A extension (`required: false`)** using **HEKT-NOVA v3.0.4**: a single-line, human- and LLM-legible telegraphic attestation header bound via **Ed25519 + SHA-256 + atomic anti-replay nonces**.

---

## 2. Agent Card Declaration (`/.well-known/agent.json`)

Agents supporting this extension advertise it under `capabilities.extensions` with `required: false` so standard A2A peers continue operating seamlessly:

```json
{
  "name": "ARCA Verified A2A Agent",
  "url": "https://example.org",
  "version": "3.0.4",
  "capabilities": {
    "streaming": false,
    "pushNotifications": false,
    "extensions": [
      {
        "uri": "https://w3id.org",
        "description": "Fail-closed Ed25519 + SHA-256 + anti-replay task verification",
        "required": false,
        "params": {
          "mimeType": "application/hekt-nova",
          "algorithms": ["Ed25519", "SHA-256"],
          "defaultMaxClockSkewSeconds": 300
        }
      }
    ]
  },
  "defaultInputModes": ["application/hekt-nova", "text/plain"],
  "defaultOutputModes": ["application/hekt-nova", "text/plain"]
}
```

### Graceful Degradation (`required: false`)
- **Extension-aware peers** exchange a `DataPart` (`kind: "data"`, `mimeType: "application/hekt-nova"`) carrying the signed HEKT-NOVA message alongside a human-readable `TextPart` fallback.
- **Legacy A2A peers** ignore the optional extension and process the `TextPart` without breaking schema compatibility.

---

## 3. Wire Format & Canonicalization

A `DataPart` carrying a HEKT-NOVA attestation uses the following structure inside `message.parts`:

```json
{
  "kind": "data",
  "mimeType": "application/hekt-nova",
  "data": {
    "protocol": "HEKT-NOVA-v3.0.4",
    "message": "[H::AUD] kid=arca-runtime-k1 | aud=a2a-prod | ts=1795800080 | nonce=6bfe198e2caca1e0 | sha256=<64-hex> | sig=<128-hex> -> emit=VERIFY_TRACE\n<canonical UTF-8 body>"
  }
}
```

### Deterministic Verification Pipeline (Fail-Closed)
Receivers enforcing the extension execute the following checks in strict order, rejecting on any failure:
1. **Strict Grammar & Unicode Hygiene:** Rejects ASCII/C1 controls, zero-width/bidi overrides, unclosed Markdown fences, duplicate keys, and unescaped delimiters (`|`, `=`, `->`).
2. **Domain & Action Policy:** Enforces closed domain-to-action allowlists (`AUD`, `VER`, `ETH`, `ERR`, `AGT`, `DOC`, `HER`, `EPI`). High-trust domains (`AUD`, `ETH`, `ERR`) require `sig=`.
3. **Canonical Body Binding (`SHA-256`):** Normalizes body text to **UTF-8 NFC with LF (`\n`)** line endings and verifies `sha256=` matches the digest of `lines[1:]`.
4. **Audience & Clock Skew:** Validates `aud == expected_audience` and `abs(now - ts) = p`) and non-canonical signatures (`S >= L` per RFC 8032) before verifying `sig=` over the unsigned header.
6. **Atomic Anti-Replay (`NonceStore`):** Atomically reserves `(pubkey, kid, nonce)` for `>= 900s` via `SqliteNonceStore` (single-host WAL) or `RedisNonceStore` (`SET key "1" NX EX 900` for multi-replica deployments). If the store is unavailable, verification fails closed (`NONCE_STORE_UNAVAILABLE`).
7. **Zero-Downtime Key Rollover:** `trusted_keys` maps `{kid: pubkey_hex}`, allowing overlapping active keys (`k1` + `k2`) during rotation grace periods before revoking `k1`.

---

## 4. Dual Implementations & Reproducible Benchmarks

- **Python Reference Implementation (`hekt_nova/a2a_bridge.py`, `hekt_nova/a2a_server.py`):** 14 pytest suites + 600,000 differential fuzzing mutations (`hekt_diff_fuzzer.py`).
- **Zero-Dependency TypeScript/Node.js Implementation (`packages/hekt-nova-ts`):** Pure `BigInt` Twisted Edwards curve checks + 139/139 official UTF-8 hex conformance vectors (`Mismatches: 0`).
- **HTTP JSON-RPC Pilot (`benchmark/a2a_pilot.py`):**
  - **Adversarial Suite (5 scenarios):** Plain A2A `20.0% (1/5)` vs. HEKT-NOVA v3.0.4 Fail-Closed **`100.0% (5/5)`** (`7.76 ms` avg).
  - **Concurrent Legitimate Load (`N=100`, 10 workers, live `k1 -> k2` key rollover):** **`100/100` accepted (`0.0%` false positives)**; pure Ed25519+SHA-256 verify **`p50 = 2.942 ms` (`p99 = 4.138 ms`)**.

---

## 5. Questions for A2A Working Group Feedback

1. Should `application/hekt-nova` also support an optional JWS detached-payload profile for ecosystems already standardized on JOSE/COSE key management?
2. Would a standard JSON-RPC error code range (e.g., `-32001` for attestation/replay rejection) be helpful for interoperable client retry handling across A2A servers?
