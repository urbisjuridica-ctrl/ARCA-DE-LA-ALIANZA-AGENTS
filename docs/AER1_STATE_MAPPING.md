# HEKT-NOVA v3.0.5 <-> AER-1 State-Level Interoperability Mapping

**Status:** Normative State-Machine Alignment Specification (`v3.0.5`)  
**Context:** A2A Operation-Level Execution Evidence & Audit Lifecycle (`a2aproject/A2A` Discussion)  
**Core Invariant:** *An unchecked claim is an explicit, written, fail-closed state—never an absence and never rounded up to verified.*

---

## 1. Architectural Premise: Written State vs. Ledger Absence

When auditing multi-agent task lifecycles across independent specifications, the primary failure mode is ambiguity between:
1. **A claim that never arrived**, and
2. **A claim that arrived, was cryptographically bound, and has not yet been evaluated by an external verifier.**

Both **HEKT-NOVA v3.0.5** and **AER-1** eliminate this ambiguity at the state-machine level by enforcing that every admitted claim produces an explicit, non-destructive witness record before any external execution check runs.

---

## 2. Three Normative Properties (HEKT-NOVA v3.0.5)

1. **Fail-Closed Pre-Check Classification (`SPEC_v3_0_0.md`, `hekt_external_verifier.py`):**
   * When a message parses cleanly and passes `Ed25519` signature + canonical `sha256` payload binding, but has not yet been paired with external execution evidence, the verifier assigns the explicit classification **`UNVERIFIED`** (distinct from both `REJECTED` and `VALID`).
   * In high-trust domains (`[H::AUD]`, `[H::ETH]`, `[H::ERR]`), `UNVERIFIED` **fails closed by default**: downstream consumers and middleware (`@hekt_require_verified_input`, `hekt-proxy`) MUST NOT treat an `UNVERIFIED` claim as verified.

2. **Explicit Append-Only Ledger Row on Arrival (`reconciler_audit.py` -> `witness_ledger.jsonl`):**
   * When a claim arrives with no paired external execution trace (`external_trace is None`), the reconciler writes an explicit hash-chained row into the append-only witness ledger:
     * `verdict`: `"INCONCLUSIVE"` (or `"NOT_CHECKED"` at ingress)
     * `reason`: `"MISSING_EXTERNAL_TRACE"`
     * `claim_id`: unique operation/claim identifier
     * `header_sha256`: SHA-256 digest of the canonical signed header
     * `prev_row_hash` -> `row_hash`: cryptographic hash chain link
   * Any auditor scanning the ledger can distinguish an unchecked claim from a non-existent claim without heuristics.

3. **Non-Destructive Append-Only Resolution (`INCONCLUSIVE` -> `MATCH` | `MISMATCH`):**
   * When an external verifier later evaluates the execution trace for the same `claim_id`, the prior `INCONCLUSIVE` row is **never mutated, deleted, or overwritten**.
   * Instead, the reconciler appends a new hash-chained row (`verdict: "MATCH"` or `verdict: "MISMATCH"`) referencing the same `claim_id` and linking via `prev_row_hash`. Both the original arrival timestamp of the unchecked claim and the subsequent evaluation outcome survive intact.

---

## 3. One-to-One State Mapping Table (`HEKT-NOVA v3.0.5` <-> `AER-1`)

| Lifecycle Phase | HEKT-NOVA Verifier State (`hekt_external_verifier.py`) | HEKT-NOVA Witness Ledger Verdict (`reconciler_audit.py`) | AER-1 Outcome Equivalent | Normative Semantics & Downstream Effect |
| :--- | :--- | :--- | :--- | :--- |
| **0. Malformed / Forged / Replay** | `REJECTED` | *(Rejected before ledger admission / `[H::ERR]`)* | Rejected / Invalid | Fails closed immediately (`INVALID_SIGNATURE`, `REPLAY_DETECTED`, `BODY_HASH_MISMATCH`). |
| **1. Claim Landed, No Check Yet** | `UNVERIFIED` *(or `WELL_FORMED` if unsigned)* | `INCONCLUSIVE` (`reason="MISSING_EXTERNAL_TRACE"`) | **`"not checked"`** | Written, hash-chained row. Fails closed in `AUD`/`ETH`/`ERR`; never rounded up to verified. |
| **2. External Check Matches Claim** | `VALID` | `MATCH` *(appended row for `claim_id`)* | Verified (`verified`) | Appended after `INCONCLUSIVE`; confirms `Claim == Check` over canonical payload bytes. |
| **3. External Check Contradicts Claim** | `REJECTED` / `[H::ERR]` | `MISMATCH` *(appended row for `claim_id`)* | Failed Check (`failed`) | Appended after `INCONCLUSIVE`; preserves both the original claim and the discrepancy proof. |
| **4. Duplicate / Conflicting Second Resolution** | `[H::ERR]` | `CONFLICT` (`reason="DUPLICATE_OR_CONFLICTING_RESOLUTION"`) | Ledger Anomaly (`anomaly`) | Preserves the original `MATCH` / `MISMATCH` verdict intact without conflating ledger duplication with claim failure. |

---

## 4. Cross-Specification Audit Guarantees

* **Canonical Byte Binding:** Both specifications compute digests over exact canonical payload bytes (`sha256=<64hex>` in HEKT-NOVA), keeping routing/record labels outside the committed payload digest.
* **Zero Silent Promotion:** Neither runtime can promote `"not checked"` / `UNVERIFIED` (`INCONCLUSIVE`) to verified without an appended external check record.
* **Mutual Lifecycle Auditability:** An AER-1 auditor inspecting a HEKT-NOVA `witness_ledger.jsonl` (or vice versa) can verify the exact sequence `Arrival (INCONCLUSIVE / not checked) -> Evaluation (MATCH | MISMATCH)` without lossy outcome translation.

---

## 5. Trust Boundary, Core Scope & Executable Adapter

* **Trust Boundary (Claim vs. Check Independence):** The agent producing a `Claim` MUST NOT share signing keys (`kid`) or write permissions with the external verifier (`Check`) or the append-only `witness_ledger.jsonl`. In production deployments, verification runs either in an isolated sidecar proxy (`hekt-proxy`) or an external harness process outside the LLM execution sandbox.
* **Minimal Core vs. Optional Extensions:** State-level AER-1 interoperability depends strictly on the minimal deterministic core (`hekt_external_verifier.py` + `reconciler_audit.py`: canonical SHA-256 digests, state classification, and hash-chained append-only ledger). Post-quantum signatures/ciphers (`pqc_hybrid.py`, `pqc_cipher.py`), JWS adapters, and multi-hop delegation chains are strictly optional extensions.
* **Executable Reference Adapter:** `hekt_nova/aer1_adapter.py` (`ledger_row_to_aer1_receipt`) provides a deterministic Python translation layer mapping `INCONCLUSIVE` / `NOT_CHECKED` -> `"not checked"`, `MATCH` -> `"verified"`, and `MISMATCH` -> `"failed"`.


---

## 6. Duplicate & Conflicting Resolution Edge Cases

* **Sub-reason preservation under `"not checked"`:** When `ledger_row_to_aer1_receipt` maps `NOT_CHECKED`, `INCONCLUSIVE`, or `UNVERIFIED` to AER-1 `"not checked"`, it always preserves the explicit `reason` field (`MISSING_EXTERNAL_TRACE`, `UNVERIFIED_HEADER_ONLY`, etc.) so downstream auditors never lose diagnostic granularity.
* **First-Resolution Precedence (No Silent Overwrite):** Once a `claim_id` transitions from `NOT_CHECKED` / `INCONCLUSIVE` to a terminal resolution (`MATCH` or `MISMATCH`), that resolution is immutable. Any subsequent attempt to append a second resolution for the same `claim_id` (whether duplicate or contradictory) is automatically recorded as an explicit anomaly row (`verdict="CONFLICT"`, `reason="DUPLICATE_OR_CONFLICTING_RESOLUTION"`, translated by `aer1_adapter.py` as `verification_status="verification failed"`) rather than altering the original verdict.


---

## 7. Retrospective Immutability & A2A Occurrence Retries (`v3.0.5`)

* **Core ARCA Axiom (Non-Retroactive Ledger Anomalies):** *A ledger anomaly (`CONFLICT` / `LEDGER_ANOMALY` -> AER-1 `"verification failed"` *(with separate `diagnostic: "CONFLICT"` outside `verification_status`)*) MUST NEVER retrospectively invalidate or alter the prior verified outcome (`MATCH` -> `"verified"`) of an original claim.* Both records coexist in the hash-chained ledger: the original claim remains `verified`, and the duplicate/conflicting event is isolated as an `anomaly`.
* **A2A Occurrence & Retry Semantics (`retry_of_claim_id`):** When an agent retries an operation after an indeterminate or failed attempt, it MUST emit a new `claim_id` carrying `retry_of_claim_id=<prior_claim_id>` rather than reusing or mutating the prior claim identifier, preserving distinct occurrence evidence across A2A task retries.

---

## 8. Interoperability Attribution (`AER-1` IETF Drafts)

`hekt_nova/aer1_adapter.py` is an independent clean-room interoperability adapter mapping HEKT-NOVA ledger states to the open receipt lifecycle defined in IETF drafts `draft-zambo-aer1-26` and `draft-zambo-aer1-attribution-profile-01`.
