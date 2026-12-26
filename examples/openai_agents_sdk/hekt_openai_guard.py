"""Drop-in HEKT-NOVA cryptographic guardrail & AER-1 receipt wrapper for OpenAI Agents SDK."""
from __future__ import annotations

import functools, hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production; fallback kwargs are demo placeholders only.
from hekt_nova.governance import issue_human_approval_token, verify_dispatch_boundary, verify_human_approval_token

def hekt_verified_tool(
    *,
    tool_name: str,
    private_key_hex: str,
    public_key_hex: str,
    require_human_approval: bool = False,
    trusted_approver_keys: Dict[str, str] | None = None,
    revocation_provider: Callable[[], Dict[str, Any]] | None = None,
    receipt_log_path: str | Path = "openai_agent_aer1.jsonl",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator compatible with OpenAI Agents SDK @function_tool (fail-closed Claim vs Check + AER-1)."""

    from hekt_nova.nonce_store import SqliteNonceStore
    _approval_store = SqliteNonceStore(str(receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            tok = kwargs.pop("_human_approval", None)
            exp_agent = kwargs.pop("_agent_id", None)
            exp_task = kwargs.pop("_task_id", None)
            approved = True if not require_human_approval else verify_human_approval_token(tok, expected_action=tool_name, actual_params={"args": list(args), "kwargs": kwargs}, trusted_approver_keys=trusted_approver_keys or {}, expected_agent_id=exp_agent, expected_task_id=exp_task, used_approval_ids=_approval_store)["verified"]
            grant_status = kwargs.pop("_grant_status", "active")
            key_status = kwargs.pop("_key_status", "active")

            scenario = {
                "id": f"openai-{tool_name}",
                "action": "execute",
                "approval": "simulated_valid" if approved else "absent",
                "actor": "openai-agent-01",
                "workers": [
                    {
                        "worker_id": "openai-agent-01",
                        "delegated_permissions": ["EXECUTE_ROLE_CHANGE"],
                        "human_approval_required": require_human_approval,
                        "approval": "simulated_valid" if approved else "absent",
                    }
                ],
            }
            rev = revocation_provider() if revocation_provider else {}
            gid = str(rev.get("grant_id", "grant-default"))
            kid_v = str(rev.get("kid", "kid-default"))
            dispatch = verify_dispatch_boundary(
                scenario,
                enqueued_grant_revision=int(rev.get("enqueued_grant_revision", 1)),
                current_grant_revision=int(rev.get("current_grant_revision", 1)),
                grant_id=gid,
                revoked_grant_ids=list(rev.get("revoked_grant_ids", [gid] if grant_status != "active" else [])),
                kid=kid_v,
                revoked_kids=list(rev.get("revoked_kids", [kid_v] if key_status != "active" else [])),
            )
            if dispatch.get("execution_authorization") != "permitted_in_model":
                raise PermissionError(f"HEKT-NOVA blocked dispatch: code={dispatch.get('error_code')} blockers={dispatch.get('blockers')}")

            call_payload = json.dumps({"tool": tool_name, "args": args, "kwargs": kwargs}, sort_keys=True, separators=(",", ":")).encode("utf-8")
            claim_digest = hashlib.sha256(call_payload).hexdigest()
            header = f"[H::AUD] tool={tool_name} | input_sha256={claim_digest} -> emit=EXECUTE_TOOL"
            sig = sign_header_payload(header, private_key_hex)
            if not verify_header_signature(header, sig, public_key_hex):
                raise PermissionError("HEKT-NOVA blocked dispatch: INVALID_CLAIM_SIGNATURE")

            result = fn(*args, **kwargs)
            out_bytes = json.dumps({"tool": tool_name, "input_sha256": claim_digest, "output": result}, sort_keys=True, separators=(",", ":")).encode("utf-8")
            receipt = to_aer1_draft26_receipt(
                out_bytes,
                tool_name=f"openai_agents.{tool_name}",
                tool_version="3.0.7",
                tool_scope="verified-tool-execution",
                provenance_class="EXECUTED BY HEKT_OPENAI_GUARD",
            )
            with Path(receipt_log_path).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")
            return result

        return wrapper

    return decorator

if __name__ == "__main__":
    priv, pub = generate_keypair()

    @hekt_verified_tool(tool_name="transfer_funds", private_key_hex=priv, public_key_hex=pub, require_human_approval=True, receipt_log_path="/tmp/demo_openai_aer1.jsonl")
    def transfer_funds(amount: float, recipient: str) -> Dict[str, Any]:
        return {"status": "settled", "amount": amount, "recipient": recipient}

    print("1. Approved call:", transfer_funds(amount=250.0, recipient="vendor-42", _human_approved=True))
    try:
        transfer_funds(amount=250.0, recipient="vendor-42", _human_approved=False)
    except PermissionError as exc:
        print("2. Unapproved call blocked fail-closed:", exc)
