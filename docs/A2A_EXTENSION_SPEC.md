# A2A Extension Specification: application/hekt-nova (v3.0.7-dev on main)

## 1. Key Standing at Verification Time (Check)
Recorded in the receiver witness receipt (`witness_ledger.jsonl`), because an untrusted signing time cannot prove non-revocation; evaluated via the verifier's NTP-synced UTC clock against the trust bundle's `grace_until` and `revoked_at` bounds:
- Tuple: `(kid, key_standing_at_check in {active, grace, revoked}, trust_bundle_sha256, verified_at_utc)`.

## 2. Non-Colliding JSON-RPC Error Codes (`-32051` to `-32054`)
Avoids A2A standard codes (`-32001`..`-32007`):
- `-32051` `HEKT_REPLAY_NONCE_REUSED`: Same nonce already consumed (non-retryable with same nonce; re-sign with a fresh nonce).
- `-32052` `HEKT_INVALID_SIGNATURE`: Bad Ed25519 signature or subgroup check (non-retryable).
- `-32053` `HEKT_KEY_UNTRUSTED_OR_REVOKED`: Unknown `kid` or key revoked at `verified_at_utc` (non-retryable).
- `-32054` `HEKT_NONCE_STORE_UNAVAILABLE`: Anti-replay store unreachable; fails closed (transient, retryable with backoff).
