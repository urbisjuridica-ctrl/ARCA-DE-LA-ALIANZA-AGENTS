"""Drop-in LangGraph node wrapper & chained AER-1 witness trail for EU AI Act Art. 12 compliance."""
from __future__ import annotations

import functools, hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production; fallback state flags are demo placeholders only.
from hekt_nova.governance import verify_dispatch_boundary, verify_human_approval_token

def hekt_langgraph_node(
    *,
    node_name: str,
    private_key_hex: str,
    public_key_hex: str,
    require_human_approval: bool = False,
    trusted_approver_keys: Optional[Dict[str, str]] = None,
    revocation_provider: Optional[Callable[[], Dict[str, Any]]] = None,
    receipt_log_path: str | Path = "langgraph_eu_ai_act_aer1.jsonl",
) -> Callable[[Callable[[Dict[str, Any]], Dict[str, Any]]], Callable[[Dict[str, Any]], Dict[str, Any]]]:
    """Wraps a LangGraph state-transition node with fail-closed dispatch checks and hash-chained AER-1 receipts."""

    from hekt_nova.nonce_store import SqliteNonceStore
    _approval_store = SqliteNonceStore(str(receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)
    def decorator(fn: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
        @functools.wraps(fn)
        def wrapper(state: Dict[str, Any]) -> Dict[str, Any]:
            clean_state = {k: v for k, v in state.items() if not k.startswith("_") and k != "human_approval"}
            approved = True if not require_human_approval else verify_human_approval_token(state.get("human_approval"), expected_action=node_name, actual_params=clean_state, trusted_approver_keys=trusted_approver_keys or {}, expected_agent_id=state.get("_agent_id"), expected_task_id=state.get("_task_id"), used_approval_ids=_approval_store)["verified"]
            grant_revoked = bool(state.get("grant_revoked", False))
            key_revoked = bool(state.get("key_revoked", False))
            prev_receipt_hash: Optional[str] = state.get("_last_aer1_metadata_hash")

            scenario = {
                "id": f"lg-{node_name}",
                "action": "execute",
                "actor": f"langgraph-{node_name}",
                "approval": "simulated_valid" if approved else "absent",
                "workers": [
                    {
                        "worker_id": f"langgraph-{node_name}",
                        "delegated_permissions": ["EXECUTE_ROLE_CHANGE"],
                        "human_approval_required": require_human_approval,
                    }
                ],
            }
            rev = revocation_provider() if revocation_provider else {}
            gid = str(rev.get("grant_id", f"lg-grant-{node_name}"))
            kid_v = str(rev.get("kid", f"lg-kid-{node_name}"))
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
                err_code = (dispatch.get("dispatch_check") or {}).get("error_code") or -32050
                raise PermissionError(f"HEKT-NOVA blocked LangGraph node '{node_name}': code={err_code} blockers={dispatch.get('blockers')}")

            clean_in = {k: v for k, v in state.items() if not k.startswith("_")}
            in_digest = hashlib.sha256(json.dumps(clean_in, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
            header = f"[H::AUD] node={node_name} | state_in_sha256={in_digest} -> emit=TRANSITION_NODE"
            sig = sign_header_payload(header, private_key_hex)
            if not verify_header_signature(header, sig, public_key_hex):
                raise PermissionError(f"HEKT-NOVA blocked LangGraph node '{node_name}': INVALID_CLAIM_SIGNATURE")

            delta = fn(state)
            next_state = {**state, **(delta or {})}
            clean_out = {k: v for k, v in next_state.items() if not k.startswith("_")}
            step_record = {
                "node": node_name,
                "prev_receipt_hash": prev_receipt_hash,
                "state_in_sha256": in_digest,
                "state_out": clean_out,
            }
            out_bytes = json.dumps(step_record, sort_keys=True, separators=(",", ":")).encode("utf-8")
            receipt = to_aer1_draft26_receipt(
                out_bytes,
                tool_name=f"langgraph.{node_name}",
                tool_version="3.0.7",
                tool_scope="eu-ai-act-art12-graph-step",
                provenance_class="EXECUTED BY HEKT_LANGGRAPH_GUARD",
            )
            with Path(receipt_log_path).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")

            next_state["_last_aer1_metadata_hash"] = receipt["metadata_hash"]
            return next_state

        return wrapper

    return decorator

if __name__ == "__main__":
    priv, pub = generate_keypair()
    log_path = Path("/tmp/demo_langgraph_eu_ai_act.jsonl")
    if log_path.exists():
        log_path.unlink()

    @hekt_langgraph_node(node_name="risk_assessment", private_key_hex=priv, public_key_hex=pub, require_human_approval=False, receipt_log_path=log_path)
    def risk_assessment(state: Dict[str, Any]) -> Dict[str, Any]:
        return {"risk_tier": "high_risk", "recommended_action": "escalate_credit_limit"}

    @hekt_langgraph_node(node_name="human_gate_execute", private_key_hex=priv, public_key_hex=pub, require_human_approval=True, receipt_log_path=log_path)
    def human_gate_execute(state: Dict[str, Any]) -> Dict[str, Any]:
        return {"executed": True, "decision": state["recommended_action"]}

    s1 = risk_assessment({"applicant_id": "APP-77", "human_approved": True})
    s2 = human_gate_execute(s1)
    print("1. Chained LangGraph run completed:", {"executed": s2["executed"], "tail_receipt": s2["_last_aer1_metadata_hash"]})
