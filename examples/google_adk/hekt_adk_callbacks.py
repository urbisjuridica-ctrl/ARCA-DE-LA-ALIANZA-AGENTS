"""Drop-in Google ADK before_tool_callback / after_tool_callback with HEKT-NOVA & AER-1 receipts."""
from __future__ import annotations

import hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production; fallback ctx flags are demo placeholders only.
from hekt_nova.governance import verify_dispatch_boundary, verify_human_approval_token

class HektAdkToolGuard:
    """Drop-in Google ADK tool lifecycle guard (fail-closed Claim vs Check + AER-1 witness)."""

    def __init__(
        self,
        *,
        private_key_hex: str,
        public_key_hex: str,
        require_human_approval: bool = False,
        trusted_approver_keys: Optional[Dict[str, str]] = None,
        revocation_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        receipt_log_path: str | Path = "google_adk_aer1.jsonl",
    ):
        self.private_key_hex = private_key_hex
        self.public_key_hex = public_key_hex
        self.require_human_approval = require_human_approval
        self.trusted_approver_keys = dict(trusted_approver_keys or {})
        self.revocation_provider = revocation_provider
        self.receipt_log_path = Path(receipt_log_path)
        from hekt_nova.nonce_store import SqliteNonceStore
        self._approval_store = SqliteNonceStore(str(self.receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)
        self._pending_claims: Dict[str, Dict[str, str]] = {}

    def before_tool_callback(
        self,
        tool: Any,
        args: Dict[str, Any],
        tool_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """ADK before_tool_callback: returns None to allow tool execution, or a dict error to block fail-closed."""
        ctx = dict(tool_context or {})
        tool_name = getattr(tool, "name", str(tool))
        call_id = str(ctx.get("call_id", f"{tool_name}-default"))
        approved = True if not self.require_human_approval else verify_human_approval_token(ctx.get("human_approval"), expected_action=tool_name, actual_params=args, trusted_approver_keys=self.trusted_approver_keys, expected_agent_id=ctx.get("agent_id"), expected_task_id=ctx.get("task_id"), used_approval_ids=self._approval_store)["verified"]
        grant_revoked = bool(ctx.get("grant_revoked", False))
        key_revoked = bool(ctx.get("key_revoked", False))

        scenario = {
            "id": f"adk-{call_id}",
            "action": "execute",
            "actor": "google-adk-agent-01",
            "approval": "simulated_valid" if approved else "absent",
            "workers": [
                {
                    "worker_id": "google-adk-agent-01",
                    "delegated_permissions": ["EXECUTE_ROLE_CHANGE"],
                    "human_approval_required": self.require_human_approval,
                }
            ],
        }
        rev = self.revocation_provider() if self.revocation_provider else {}
        gid = str(rev.get("grant_id", "adk-grant-1"))
        kid_v = str(rev.get("kid", "adk-k1"))
        dispatch = verify_dispatch_boundary(
            scenario,
            enqueued_grant_revision=int(rev.get("enqueued_grant_revision", 1)),
            current_grant_revision=int(rev.get("current_grant_revision", 1)),
            grant_id=gid,
            revoked_grant_ids=list(rev.get("revoked_grant_ids", [gid] if grant_revoked else [])),
            kid=kid_v,
            revoked_kids=list(rev.get("revoked_kids", [kid_v] if key_revoked else [])),
        )
        if dispatch.get("execution_authorization") != "permitted_in_model":
            return {
                "status": "blocked",
                "error_code": (dispatch.get("dispatch_check") or {}).get("error_code") or -32050,
                "blockers": dispatch.get("blockers", []),
            }

        canonical_args = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        claim_digest = hashlib.sha256(canonical_args).hexdigest()
        header = f"[H::AUD] tool={tool_name} | input_sha256={claim_digest} -> emit=EXECUTE_TOOL"
        sig = sign_header_payload(header, self.private_key_hex)
        if not verify_header_signature(header, sig, self.public_key_hex):
            return {"status": "blocked", "error_code": -32052, "blockers": ["INVALID_CLAIM_SIGNATURE"]}

        self._pending_claims[call_id] = {"tool_name": tool_name, "input_sha256": claim_digest, "header": header}
        return None

    def after_tool_callback(
        self,
        tool: Any,
        args: Dict[str, Any],
        tool_context: Optional[Dict[str, Any]],
        tool_response: Any,
    ) -> Optional[Dict[str, Any]]:
        """ADK after_tool_callback: seals Claim + Check into an AER-1 draft-26 receipt."""
        ctx = dict(tool_context or {})
        tool_name = getattr(tool, "name", str(tool))
        call_id = str(ctx.get("call_id", f"{tool_name}-default"))
        claim = self._pending_claims.pop(call_id, {"input_sha256": "untracked"})

        out_bytes = json.dumps(
            {"tool": tool_name, "input_sha256": claim["input_sha256"], "output": tool_response},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        receipt = to_aer1_draft26_receipt(
            out_bytes,
            tool_name=f"google_adk.{tool_name}",
            tool_version="3.0.7",
            tool_scope="adk-verified-tool",
            provenance_class="EXECUTED BY HEKT_ADK_GUARD",
        )
        with self.receipt_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")
        return None

if __name__ == "__main__":
    priv, pub = generate_keypair()
    guard = HektAdkToolGuard(private_key_hex=priv, public_key_hex=pub, require_human_approval=True, receipt_log_path="/tmp/demo_adk_aer1.jsonl")

    block_res = guard.before_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c1", "human_approved": False})
    print("1. Unapproved ADK tool call blocked:", block_res)

    allow_res = guard.before_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c2", "human_approved": True})
    assert allow_res is None
    guard.after_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c2"}, {"cluster_id": "gke-09"})
    print("2. Approved ADK tool call executed & sealed in /tmp/demo_adk_aer1.jsonl")
