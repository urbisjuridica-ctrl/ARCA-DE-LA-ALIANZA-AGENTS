# A2A Extension Specification: application/hekt-nova (v3.0.7)

## 1. Key Standing at Verification Time (Grace-Window Auditability)
Under the Claim vs. Check separation (hekt_external_verifier.py + witness_ledger.jsonl), key standing during overlapping key-rotation windows (k1 -> k2) MUST be recorded in the receiver witness receipt (Check), evaluated against the verifier NTP-synced UTC clock and the active trust bundle lifecycle timestamps (valid_from, grace_until, revoked_at).

Every verified receipt MUST record the forensic tuple:
- kid: Key identifier used to verify the signature.
- key_standing_at_check: active | grace | revoked at verified_at_utc.
- trust_bundle_sha256: Canonical SHA-256 digest of the active trust bundle.
- verified_at_utc: ISO-8601 UTC timestamp when the check executed.

## 2. Disjoint JSON-RPC Error Taxonomy & Retry Semantics (Fail-Closed)
- -32001 REPLAY_NONCE_REUSED: Exact nonce already consumed in SqliteNonceStore (non-retryable with the same message/nonce).
- -32002 INVALID_SIGNATURE: Ed25519 signature mismatch, subgroup/torsion failure, or untrusted/revoked kid (non-retryable).
- -32003 NONCE_STORE_UNAVAILABLE: Backing anti-replay store unreachable; fails closed (transient, retryable with backoff).
