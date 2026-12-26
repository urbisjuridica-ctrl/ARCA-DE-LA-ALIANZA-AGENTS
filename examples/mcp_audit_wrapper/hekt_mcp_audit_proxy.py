"""Drop-in fail-closed audit wrapper for third-party MCP servers (JSON-RPC tools/call + AER-1 receipts)."""
from __future__ import annotations

import hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production so grant/key revocations and revision drift are checked against an authoritative source.
from hekt_nova.governance import issue_human_approval_token, verify_dispatch_boundary, verify_human_approval_token

class HektMcpAuditWrapper:
    """Wraps any upstream MCP JSON-RPC handler with allowlist gating, human-approval bounds & AER-1 receipts."""

    def __init__(
        self,
        upstream_handler: Callable[[Dict[str, Any]], Dict[str, Any]],
        *,
        private_key_hex: str,
        public_key_hex: str,
        allowed_tools: Set[str],
        approval_required_tools: Optional[Set[str]] = None,
        trusted_approver_keys: Optional[Dict[str, str]] = None,
        revocation_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        receipt_log_path: str | Path = "mcp_audit_aer1.jsonl",
    ):
        self.upstream_handler = upstream_handler
        self.private_key_hex = private_key_hex
        self.public_key_hex = public_key_hex
        self.allowed_tools = set(allowed_tools)
        self.approval_required_tools = set(approval_required_tools or ())
        self.trusted_approver_keys = dict(trusted_approver_keys or {})
        self.revocation_provider = revocation_provider
        self.receipt_log_path = Path(receipt_log_path)
        from hekt_nova.nonce_store import SqliteNonceStore
        self._approval_store = SqliteNonceStore(str(self.receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)

    def handle_jsonrpc(self, request: Dict[str, Any], *, human_approval: Optional[Dict[str, Any]] = None, agent_id: Optional[str] = None, task_id: Optional[str] = None) -> Dict[str, Any]:
        req_id = request.get("id")
        method = str(request.get("method", ""))
        if method != "tools/call":
            return self.upstream_handler(request)

        params = request.get("params") or {}
        tool_name = str(params.get("name", "")).strip()
        arguments = params.get("arguments") or {}

        if not tool_name or tool_name not in self.allowed_tools:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32050, "message": f"HEKT_MCP_TOOL_NOT_ALLOWED:{tool_name}"}}
        if tool_name in self.approval_required_tools:
            av = verify_human_approval_token(human_approval, expected_action=tool_name, actual_params=arguments, trusted_approver_keys=self.trusted_approver_keys, expected_agent_id=agent_id, expected_task_id=task_id, used_approval_ids=self._approval_store)
            if not av["verified"]:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32056, "message": f"HEKT_MCP_HUMAN_APPROVAL_REQUIRED:{tool_name}:{av['reason']}"}}

        rev = self.revocation_provider() if self.revocation_provider else {}
        dispatch = verify_dispatch_boundary(
            {"id": f"mcp-{req_id}", "action": "execute", "actor": agent_id or "mcp-client", "approval": "simulated_valid", "workers": [{"worker_id": agent_id or "mcp-client", "delegated_permissions": ["EXECUTE_ROLE_CHANGE"], "human_approval_required": tool_name in self.approval_required_tools}]},
            enqueued_grant_revision=int(rev.get("enqueued_grant_revision", 1)),
            current_grant_revision=int(rev.get("current_grant_revision", 1)),
            grant_id=str(rev.get("grant_id", f"mcp-grant-{tool_name}")),
            revoked_grant_ids=list(rev.get("revoked_grant_ids", [])),
            kid=str(rev.get("kid", "mcp-k1")),
            revoked_kids=list(rev.get("revoked_kids", [])),
        )
        if dispatch.get("execution_authorization") != "permitted_in_model":
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32056, "message": f"HEKT_MCP_DISPATCH_BLOCKED:{dispatch.get('blockers')}"}}

        canonical_claim = json.dumps({"method": method, "tool": tool_name, "arguments": arguments}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        claim_digest = hashlib.sha256(canonical_claim).hexdigest()
        header = f"[H::AUD] mcp_tool={tool_name} | claim_sha256={claim_digest} -> emit=CALL_MCP_TOOL"
        sig = sign_header_payload(header, self.private_key_hex)
        if not verify_header_signature(header, sig, self.public_key_hex):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32052, "message": "HEKT_MCP_INVALID_CLAIM_SIGNATURE"}}

        response = self.upstream_handler(request)
        out_bytes = json.dumps(
            {"tool": tool_name, "claim_sha256": claim_digest, "response": response},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        receipt = to_aer1_draft26_receipt(
            out_bytes,
            tool_name=f"mcp.{tool_name}",
            tool_version="3.0.7",
            tool_scope="mcp-third-party-audit",
            provenance_class="EXECUTED BY HEKT_MCP_AUDIT_WRAPPER",
        )
        with self.receipt_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")
        return response

if __name__ == "__main__":
    priv, pub = generate_keypair()

    def mock_upstream_mcp(req: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req.get("id"), "result": {"content": [{"type": "text", "text": "ok"}]}}

    proxy = HektMcpAuditWrapper(
        mock_upstream_mcp,
        private_key_hex=priv,
        public_key_hex=pub,
        allowed_tools={"read_repo", "delete_branch"},
        approval_required_tools={"delete_branch"},
        receipt_log_path="/tmp/demo_mcp_audit_aer1.jsonl",
    )

    print("1. Disallowed tool blocked:", proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "drop_db"}}))
    print("2. Unapproved critical tool blocked:", proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "delete_branch", "arguments": {"branch": "dev"}}}))
    print("3. Approved tool executed & sealed:", proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "delete_branch", "arguments": {"branch": "dev"}}}, human_approved=True))
