# Production Reference: A2A + MCP + Witness Ledger + AER-1 (`HEKT-NOVA v3.6.0`)

End-to-end verifiable multi-agent reference pipeline (`demo_e2e.py`) and 1-command Docker A2A server:
1. **A2A Agent Card & Handoff (`verify_a2a_handoff` + `SqliteNonceStore`):** Verifies `jsonrpc.id`, `taskId`, canonical SHA-256 digests, and replay protection.
2. **Ed25519 Signed Claim (`SignedAgentEmitter`):** Binds `claim_id`, `task_id`, and `grant_id`.
3. **Append-Only Ledger & Checkpoint (`reconciler_audit`):** Separates `NOT_CHECKED` claim arrival from external `MATCH` verification with Ed25519-signed checkpoints.
4. **Correlated MCP Tool & AER-1 Receipt:** Queries causal traces via `query_correlated_ledger` and exports portable **AER-1** receipts (`ledger_row_to_aer1_receipt`).

## Option A: 1-Command Docker Run (Zero Local Dependencies)
```bash
cd examples/production_mcp_a2a_e2e
docker build -t hekt-nova-a2a:3.6.0 .
docker run --rm -p 8080:8080 hekt-nova-a2a:3.6.0
# In another terminal: curl -s http://127.0.0
# Or run the full E2E audit pipeline inside the container:
docker run --rm hekt-nova-a2a:3.6.0 python3 /app/demo_e2e.py
```

## Option B: Local Python Run
```bash
pip install "hekt-nova[crypto]==3.6.0"
python3 examples/production_mcp_a2a_e2e/demo_e2e.py
```
