# Production Reference: A2A + MCP + Witness Ledger + AER-1 (`HEKT-NOVA v3.5.0`)

End-to-end verifiable multi-agent reference pipeline (`demo_e2e.py`):
1. A2A Agent Card & handoff verification (`verify_a2a_handoff` + `SqliteNonceStore`)
2. Ed25519 signed claim (`SignedAgentEmitter` with `task_id` & `grant_id`)
3. Append-only ledger reconciliation & signed checkpoint (`reconciler_audit`)
4. Correlated MCP tool query (`query_correlated_ledger`) & portable **AER-1** receipt (`ledger_row_to_aer1_receipt`)

```bash
pip install "hekt-nova[crypto]==3.5.0"
python3 examples/production_mcp_a2a_e2e/demo_e2e.py
```
