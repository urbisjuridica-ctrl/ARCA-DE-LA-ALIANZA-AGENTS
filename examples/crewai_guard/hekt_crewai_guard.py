"""Drop-in CrewAI task/step guardrail enforcing audit separation, human approval & AER-1 receipts."""
from __future__ import annotations

import hashlib, json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
# NOTE: Inject `revocation_provider` in production; fallback bool flags are demo placeholders only.
from hekt_nova.governance import verify_dispatch_boundary, verify_human_approval_token

class HektCrewAIGuard:
    """Drop-in CrewAI task_callback & pre-task gate (fail-closed separation of duties + AER-1 witness)."""

    def __init__(
        self,
        *,
        private_key_hex: str,
        public_key_hex: str,
        revocation_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        receipt_log_path: str | Path = "crewai_aer1.jsonl",
    ):
        self.private_key_hex = private_key_hex
        self.public_key_hex = public_key_hex
        self.revocation_provider = revocation_provider
        self.receipt_log_path = Path(receipt_log_path)
        from hekt_nova.nonce_store import SqliteNonceStore
        self._approval_store = SqliteNonceStore(str(self.receipt_log_path) + ".approvals.sqlite3", retention_seconds=86400)

    def authorize_task(
        self,
        *,
        task_id: str,
        agent_id: str,
        agent_responsibilities: List[str],
        delegated_permissions: List[str],
        action: str = "execute",
        require_human_approval: bool = False,
        human_approval: Dict[str, Any] | None = None,
        trusted_approver_keys: Dict[str, str] | None = None,
        task_params: Any = None,
        grant_revoked: bool = False,
    ) -> Dict[str, Any]:
        """Pre-task fail-closed gate: blocks audit role conflicts, missing scopes, revocations & unapproved actions."""
        is_transfer = action == "transfer"
        workers = [
            {
                "worker_id": agent_id,
                "primary_responsibilities": list(agent_responsibilities),
                "delegated_permissions": list(delegated_permissions),
                "human_approval_required": require_human_approval,
                "utilization_pct": 50.0,
            }
        ]
        if is_transfer:
            workers.append(
                {
                    "worker_id": "crewai-lead",
                    "primary_responsibilities": ["incident_routing"],
                    "delegated_permissions": ["ROUTE_INCIDENT"],
                    "utilization_pct": 110.0,
                }
            )
        scenario: Dict[str, Any] = {
            "id": task_id,
            "action": action,
            "actor": agent_id,
            "approval": "simulated_valid" if (not require_human_approval or verify_human_approval_token(human_approval, expected_action=action, actual_params=task_params if task_params is not None else {"task_id": task_id, "agent_id": agent_id}, trusted_approver_keys=trusted_approver_keys or {}, expected_agent_id=agent_id, expected_task_id=task_id, used_approval_ids=self._approval_store)["verified"]) else "absent",
            "workers": workers,
        }
        if is_transfer:
            scenario["recipient"] = agent_id

        rev = self.revocation_provider() if self.revocation_provider else {}
        gid = str(rev.get("grant_id", f"crew-grant-{task_id}"))
        kid_v = str(rev.get("kid", f"crew-kid-{agent_id}"))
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
            raise PermissionError(f"HEKT-NOVA blocked CrewAI task '{task_id}': code={err_code} blockers={dispatch.get('blockers')}")
        return dispatch

    def task_callback(self, task_output: Any) -> None:
        """CrewAI task_callback: signs Claim digest and appends an AER-1 draft-26 receipt."""
        raw_desc = str(getattr(task_output, "description", getattr(task_output, "task_id", "crewai_task")))
        raw_out = str(getattr(task_output, "raw", task_output))
        agent_role = str(getattr(task_output, "agent", "crewai_agent"))

        claim_digest = hashlib.sha256(raw_desc.encode("utf-8")).hexdigest()
        header = f"[H::AUD] agent={agent_role} | task_sha256={claim_digest} -> emit=COMPLETE_TASK"
        sig = sign_header_payload(header, self.private_key_hex)
        if not verify_header_signature(header, sig, self.public_key_hex):
            raise PermissionError("HEKT-NOVA blocked CrewAI receipt: INVALID_CLAIM_SIGNATURE")

        out_bytes = json.dumps(
            {"agent": agent_role, "task_sha256": claim_digest, "output": raw_out},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        receipt = to_aer1_draft26_receipt(
            out_bytes,
            tool_name=f"crewai.{agent_role}",
            tool_version="3.0.7",
            tool_scope="crewai-task-witness",
            provenance_class="EXECUTED BY HEKT_CREWAI_GUARD",
        )
        with self.receipt_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")

if __name__ == "__main__":
    priv, pub = generate_keypair()
    guard = HektCrewAIGuard(private_key_hex=priv, public_key_hex=pub, receipt_log_path="/tmp/demo_crewai_aer1.jsonl")

    try:
        guard.authorize_task(
            task_id="T-AUDIT-1",
            agent_id="auditor-agent",
            agent_responsibilities=["independent_review", "incident_routing"],
            delegated_permissions=["ROUTE_INCIDENT"],
            action="transfer",
        )
    except PermissionError as exc:
        print("1. Audit separation conflict blocked fail-closed:", exc)

    guard.authorize_task(
        task_id="T-OPS-2",
        agent_id="ops-agent",
        agent_responsibilities=["incident_routing"],
        delegated_permissions=["ROUTE_INCIDENT"],
        action="incident_routing",
    )
    guard.task_callback({"task_id": "T-OPS-2", "agent": "ops-agent", "raw": "Incident routed to L2"})
    print("2. Valid CrewAI task authorized & sealed in /tmp/demo_crewai_aer1.jsonl")
