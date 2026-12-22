# Third-Party MCP Server + HEKT-NOVA Drop-In Audit Wrapper

Wrap any upstream **Model Context Protocol (MCP)** JSON-RPC handler (`tools/call`) with `HektMcpAuditWrapper` to enforce:

1. **Strict tool allowlisting (`-32050`)**: blocks fail-closed any `tools/call` targeting a tool outside `allowed_tools` before reaching the upstream MCP server.
2. **Human-approval gate on high-risk tools (`-32056`)**: blocks critical tools (`approval_required_tools`) unless explicit `human_approved=True` is present at dispatch.
3. **Ed25519 Claim attestation + AER-1 (draft-26, Table 1) witness receipt**: binds the canonical tool request digest and upstream MCP response into `mcp_audit_aer1.jsonl`.

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/mcp_audit_wrapper/hekt_mcp_audit_proxy.py
```
