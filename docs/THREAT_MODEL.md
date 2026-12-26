# HEKT-NOVA v3.4.0 — One-Page Threat Model

This document defines the security boundary for **`HEKT-NOVA v3.4.0`** (`verify_dual_signed_hekt_and_aer1` and the reference two-process handoff gate). It specifies what an untrusted producer or network attacker controls, what forms the Trusted Computing Base (TCB), what attacks fail closed, and what remains out of scope.

---

## 1. System Roles & Trusted Computing Base (TCB)

| Component | Trust Level | Responsibility & Isolation Requirement |
| :--- | :--- | :--- |
| **Producer Agent (`Claim`)** | **Untrusted** | Proposes task outputs (`[H::EPI] ... -> emit=<ACTION>`) signed with its own Ed25519 key (`producer_pub_key_hex`). May be prompt-injected, hallucinating, or actively malicious. |
| **Transport / Handoff Channel** | **Untrusted** | Carries signed envelopes and AER-1 JSON receipts. Subject to replay, field injection, truncation, and retargeting. |
| **Independent Verifier (`Check`)** | **Trusted (TCB)** | Runs in an isolated process/container/user with its own Ed25519 private key (`HEKT_PRIVATE_KEY_FILE` / KMS) inaccessible to the producer. Inspects external evidence directly (e.g., filesystem digest, test runner exit code, or external tool trace) against a closed schema before signing `[H::AUD] ... -> emit=VERIFY_TRACE`. |
| **Execution Gate & Nonce Store** | **Trusted (TCB)** | Enforces `verify_dual_signed_hekt_and_aer1` with out-of-band `trusted_verifier_keys`, `expected_audience`, `max_age_seconds`, and atomic `SqliteNonceStore` (`retention_seconds >= max(900, 2 * max_age_seconds)`) before invoking side effects. |

---

## 2. Attacker Capabilities & Mitigated Threats

1. **Self-Certification (`SELF_CERTIFICATION_FORBIDDEN`):** Producer marks its own AER-1 receipt `"verified"` or reuses its own key as verifier -> rejected fail-closed.
2. **Ephemeral Sybil Verifier Key (`UNTRUSTED_VERIFIER_KEY`):** Producer generates a second Ed25519 keypair to impersonate a verifier -> rejected because `trusted_verifier_keys` is pinned out-of-band at the gate.
3. **Verb / Outcome Desynchronization (`VERIFIER_EMIT_ACTION_INVALID`):** Attacker pairs a `"verified"` receipt with a verifier header emitting `REJECT_ACTION` or a non-`[H::AUD]` domain -> rejected.
4. **Approval Retargeting (`PRODUCER_HEADER_SHA256_MISMATCH` / `TASK_ID_BINDING_MISMATCH` / `APPROVED_ACTION_MISMATCH`):** Attacker replays a valid verifier approval alongside a mutated producer action (e.g., `DELETE_PRODUCTION`) or different `task_id` -> rejected because the verifier signs `producer_header_sha256`, `task_id`, and `approved_action`.
5. **Payload & Header Field Smuggling (`PRODUCER_HEADER_UNAPPROVED_FIELD`):** Producer injects unverified parameters (`command`, `tests`) into the JSON body or `[H::...]` header -> rejected by closed body schema and `allowed_producer_header_keys`.
6. **Message Tampering & Replay (`*_PAYLOAD_SHA256_MISMATCH`, `NONCE_REPLAY_DETECTED`, `*_TIMESTAMP_EXPIRED_OR_FUTURE`):** Any byte mutation, expired timestamp, wrong audience, or duplicate nonce fails closed before `execution_permitted: true`.

---

## 3. Out of Scope & Pre-Production Requirements

1. **Verifier Compromise or Faulty Verification Logic:** If the verifier key is leaked or the verifier signs `"verified"` without inspecting real external evidence (e.g., trusting self-reported agent spans), the gate cannot detect semantic falsehoods.
2. **Same-User Local Demo Isolation:** `examples/mini_swarm_pilot/run_swarm_pilot.py` runs producer and auditor subprocesses under the same OS user for local demonstration. Production deployments must isolate the verifier's private key under a separate OS user, container, or hardware KMS.
3. **Executor Discipline:** Downstream executors must act strictly on the validated `approved_action`, `task_id`, and closed-schema payload returned by the gate, ignoring any unverified side-channel metadata.
4. **Full-Package Audit Status:** Adversarial testing in `v3.1.0`–`v3.4.0` focused on `hekt_nova/receipt_verifier.py` and the two-process handoff gate (`64/64` Python tests passing). Other modules (`delegation_chain.py`, `pqc_hybrid.py`, `pqc_cipher.py`, `packages/hekt-nova-ts`) require independent security review before high-stakes production deployment.
5. **Transport Handoff Correlation (`verify_a2a_handoff`):** `verify_a2a_handoff` enforces `expected_result_hash` and `nonce` replay checks, but authenticates neither value on its own—both must originate from a signed envelope (`verify_dual_signed_hekt_and_aer1`) or trusted out-of-band source, and replaying the same response under a fresh caller-supplied nonce is not prevented at that layer alone.
6. **Human Approval Token Scope (`verify_human_approval_token`):** Human approval tokens bind `approval_id`, `approver_id`, `action`, canonical `sha256` of `params`, `issued_at`, `expires_at`, and single-use `SqliteNonceStore` replay tracking (`HUMAN_APPROVAL_REPLAYED`). Tokens enforce `ttl_seconds <= 86400` by default (`max_ttl_seconds`) and require `retention_seconds >= (expires_at - now)` (`INSUFFICIENT_APPROVAL_RETENTION`), with single-use scoped per replay store (use shared `RedisNonceStore` across replicas). Optional `agent_id` and `task_id` (`HUMAN_APPROVAL_AGENT_MISMATCH` / `HUMAN_APPROVAL_TASK_MISMATCH`) are caller-supplied scope values rather than separate cryptographic agent authentication; in the LangGraph adapter (`hekt_langgraph_guard.py`), internal state keys prefixed with `_` are excluded from the hashed parameters.
7. **Sidecar Delegation Chain Replay (`sidecar_proxy.py`):** `X-HEKT-Chain` enforces first-seen-wins replay protection (`REPLAY_DELEGATION_CHAIN`) via persistent `SqliteNonceStore` before processing the request body; an active network MitM able to observe and replay a valid chain ahead of the legitimate sender can cause targeted DoS on that specific chain, though without gaining unauthorized execution.
