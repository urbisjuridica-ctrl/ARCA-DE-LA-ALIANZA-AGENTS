"""Drop-in Anthropic Claude Agent SDK PreToolUse / PostToolUse hooks with HEKT-NOVA & AER-1 receipts."""
from __future__ import annotations

import hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production; fallback input_data flags are demo placeholders only.
from hekt_nova.governance import issue_human_approval_token, verify_dispatch_boundary, verify_human_approval_token

class HektClaudeAgentHooks:
    """Drop-in PreToolUse / PostToolUse hooks for ClaudeAgentOptions(hooks=...)."""

    def __init__(
        self,
        *,
        private_key_hex: str,
        public_key_hex: str,
        allowed_tools: Optional[Set[str]] = None,
        approval_required_tools: Optional[Set[str]] = None,
        trusted_approver_keys: Optional[Dict[str, str]] = None,
        revocation_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        receipt_log_path: str | Path = "claude_agent_aer1.jsonl",
    ):
        self.private_key_hex = private_key_hex
        self.public_key_hex = public_key_hex
        self.allowed_tools = set(allowed_tools) if allowed_tools is not None else None
        self.approval_required_tools = set(approval_required_tools or {"Bash", "Write", "Edit"})
        self.trusted_approver_keys = dict(trusted_approver_keys or {})
        self.revocation_provider = revocation_provider
        self.receipt_log_path = Path(receipt_log_path)
        from hekt_nova.nonce_store import SqliteNonceStore
        self._approval_store = SqliteNonceStore(str(self.receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)
        self._pending_claims: Dict[str, Dict[str, str]] = {}

    def pre_tool_use(self, input_data: Dict[str, Any], tool_use_id: Optional[str] = None, context: Any = None) -> Dict[str, Any]:
        """Claude Agent SDK PreToolUse hook: returns permissionDecision='allow' or 'deny' fail-closed."""
        tool_name = str(input_data.get("tool_name", "")).strip()
        tool_input = input_data.get("tool_input") or {}
        call_id = str(tool_use_id or f"{tool_name}-default")
        approved = verify_human_approval_token(input_data.get("human_approval"), expected_action=tool_name, actual_params=tool_input, trusted_approver_keys=self.trusted_approver_keys, expected_agent_id=input_data.get("agent_id"), expected_task_id=tool_use_id, used_approval_ids=self._approval_store)["verified"]
        grant_revoked = bool(input_data.get("grant_revoked", False))

        if self.allowed_tools is not None and tool_name not in self.allowed_tools:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": f"HEKT_CLAUDE_TOOL_NOT_ALLOWED:{tool_name}",
                }
            }

        needs_approval = tool_name in self.approval_required_tools
        scenario = {
            "id": f"claude-{call_id}",
            "action": "execute",
            "actor": "claude-agent-01",
            "approval": "simulated_valid" if approved else "absent",
            "workers": [
                {
                    "worker_id": "claude-agent-01",
                    "delegated_permissions": ["EXECUTE_ROLE_CHANGE"],
                    "human_approval_required": needs_approval,
                }
            ],
        }
        rev = self.revocation_provider() if self.revocation_provider else {}
        gid = str(rev.get("grant_id", f"claude-grant-{call_id}"))
        kid_v = str(rev.get("kid", "claude-k1"))
        dispatch = verify_dispatch_boundary(
            scenario,
            enqueued_grant_revision=int(rev.get("enqueued_grant_revision", 1)),
            current_grant_revision=int(rev.get("current_grant_revision", 1)),
            grant_id=gid,
            revoked_grant_ids=list(rev.get("revoked_grant_ids", [gid] if grant_revoked else [])),
            kid=kid_v,
            revoked_kids=list(rev.get("revoked_kids", [])),
        )
        if dispatch.get("execution_authorization") != "permitted_in_model":
            err_code = (dispatch.get("dispatch_check") or {}).get("error_code") or -32050
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": f"HEKT_BLOCKED:code={err_code}:blockers={dispatch.get('blockers')}",
                }
            }

        canonical_in = json.dumps({"tool": tool_name, "input": tool_input}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        claim_digest = hashlib.sha256(canonical_in).hexdigest()
        header = f"[H::AUD] claude_tool={tool_name} | input_sha256={claim_digest} -> emit=EXECUTE_TOOL"
        sig = sign_header_payload(header, self.private_key_hex)
        if not verify_header_signature(header, sig, self.public_key_hex):
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "HEKT_INVALID_CLAIM_SIGNATURE",
                }
            }

        self._pending_claims[call_id] = {"tool_name": tool_name, "input_sha256": claim_digest}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}

    def post_tool_use(self, input_data: Dict[str, Any], tool_use_id: Optional[str] = None, context: Any = None) -> Dict[str, Any]:
        """Claude Agent SDK PostToolUse hook: seals Claim + tool_response into an AER-1 draft-26 receipt."""
        tool_name = str(input_data.get("tool_name", "")).strip()
        call_id = str(tool_use_id or f"{tool_name}-default")
        claim = self._pending_claims.pop(call_id, {"input_sha256": "untracked"})
        tool_response = input_data.get("tool_response")

        out_bytes = json.dumps(
            {"tool": tool_name, "input_sha256": claim["input_sha256"], "response": tool_response},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        receipt = to_aer1_draft26_receipt(
            out_bytes,
            tool_name=f"claude_agent_sdk.{tool_name}",
            tool_version="3.0.7",
            tool_scope="claude-sdk-hook-witness",
            provenance_class="EXECUTED BY HEKT_CLAUDE_HOOKS",
        )
        with self.receipt_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")
        return {}

if __name__ == "__main__":
    priv, pub = generate_keypair()
    hooks = HektClaudeAgentHooks(private_key_hex=priv, public_key_hex=pub, receipt_log_path="/tmp/demo_claude_aer1.jsonl")

    deny_res = hooks.pre_tool_use({"tool_name": "Bash", "tool_input": {"command": "rm -rf /tmp/test"}, "human_approved": False}, tool_use_id="tu-1")
    print("1. Unapproved Bash blocked:", deny_res["hookSpecificOutput"])

    allow_res = hooks.pre_tool_use({"tool_name": "Bash", "tool_input": {"command": "ls -la"}, "human_approved": True}, tool_use_id="tu-2")
    assert allow_res["hookSpecificOutput"]["permissionDecision"] == "allow"
    hooks.post_tool_use({"tool_name": "Bash", "tool_response": {"stdout": "ok"}}, tool_use_id="tu-2")
    print("2. Approved Bash allowed & sealed in /tmp/demo_claude_aer1.jsonl")
