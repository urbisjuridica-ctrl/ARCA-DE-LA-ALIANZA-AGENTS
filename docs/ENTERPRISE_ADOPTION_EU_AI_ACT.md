# Enterprise Adoption & EU AI Act Art. 12 Support Guide

**HEKT-NOVA** provides a cross-cutting, fail-closed cryptographic attestation layer, distributed anti-replay storage, and an append-only witness ledger for multi-agent systems in production (MCP, A2A, and HTTP/REST).

> **Regulatory scope notice:** HEKT-NOVA is an engineering tool for technical traceability and operational governance. It supports compliance workflows with verifiable technical evidence, and does not constitute legal certification or legal advice.

---

## 1. Technical Mapping to EU AI Act Art. 12 (Record-Keeping)

- **Automatic lifecycle traceability:** Enforces strict separation between agent intent (**Claim**) and external execution traces (**Check**) inside an append-only SHA-256 chain (`reconciler_audit.py` + `witness_ledger.jsonl`).
- **Cryptographic attribution & key lifecycle:** Signs payloads with **Ed25519** (and hybrid post-quantum **ML-DSA-65**), backed by dynamic key loading with TTL caching and immediate fail-closed revocation (`DynamicTrustBundle` in `trust_store.py`).
- **Distributed anti-replay enforcement:** Prevents duplicate execution across single-host (**SQLite WAL**) or multi-replica clusters (**Redis `SET NX EX`**) via `SqliteNonceStore` and `RedisNonceStore` (`nonce_store.py`).
- **Human oversight (Art. 14) & dispatch boundary checks:** Blocks unapproved external side effects fail-closed, enforces audit separation, and re-verifies grant/key standing right before dispatch (`evaluate_governance`, `verify_dispatch_boundary` in `governance.py`).
- **External auditor interoperability:** Generates and cold-verifies **AER-1 (draft-26, Table 1)** receipts with canonical input, output, and metadata SHA-256 commitments (`aer1_adapter.py`).

---

## 2. Three Production Deployment Patterns

### Pattern A: Zero-Code HTTP Sidecar (`hekt-proxy`)
```bash
export HEKT_REDIS_URL="redis://redis-cluster.internal:6379/0"
hekt-proxy --listen 0.0.0.0:8788 --upstream http://127.0.0.1:8000 --audience prod-agents --kid custody-k3 --pubkey <ED25519_PUB_HEX>
```

### Pattern B: Native MCP Server (`hekt-mcp`)
Configure `hekt-mcp` in your MCP client (`Claude Desktop`, `Cursor`, `LangGraph`) with `HEKT_REDIS_URL` set in `env` to validate tool inputs/outputs fail-closed.

### Pattern C: Programmatic Python / TypeScript Middleware
Use `DynamicTrustBundle("https://idp.internal", ttl_seconds=60)`, `RedisNonceStore`, and `verify_dispatch_boundary` inside your agent orchestrator.

---

## 3. Production Readiness Checklist

1. Set `HEKT_REDIS_URL` so all verifier replicas share atomic anti-replay state.
2. Point `DynamicTrustBundle` to an internal HTTPS `trust_bundle.json` or JWKS endpoint with a `60–300s` TTL.
3. Replicate `witness_ledger.jsonl` to immutable storage (WORM / Object Lock) for external audits.
4. Call `verify_dispatch_boundary` immediately before executing queued, human-approved actions.
