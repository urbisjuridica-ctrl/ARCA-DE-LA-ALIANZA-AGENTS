# A2A Extension Specification: `application/hekt-nova` (v3.0.7)

## 1. Key Standing at Verification Time (Grace-Window Auditability)
Under the **Claim vs. Check** separation (`hekt_external_verifier.py` + `witness_ledger.jsonl`), key standing during overlapping key-rotation windows (`k1` -> `k2`) MUST be recorded in the **receiver/verifier witness receipt (`Check`)**, never solely in the sender's self-asserted header (`Claim`), because a compromised key cannot authoritatively attest its own non-revocation.

Every verified receipt MUST record the forensic tuple:
* `kid`: Key identifier used to verify the signature.
* `key_standing_at_check`: `active` | `grace` | `revoked` at `verified_at_utc`.
* `trust_bundle_sha256`: Canonical SHA-256 digest of the verifier's active trust bundle at check time.
* `verified_at_utc`: ISO-8601 UTC timestamp when the check executed.

## 2. Disjoint Verification Error Taxonomy (Fail-Closed)
Transport/idempotency anomalies and cryptographic/trust failures MUST NOT share error codes:
* `REPLAY_NONCE_REUSED`: Exact message/nonce already consumed in `SqliteNonceStore` (duplicate transport/idempotency condition).
* `INVALID_SIGNATURE`: Ed25519 signature mismatch, subgroup/torsion failure, or untrusted `kid` (integrity/authenticity failure).
* `NONCE_STORE_UNAVAILABLE`: Backing anti-replay store unreachable (fails closed; never waives verification).
