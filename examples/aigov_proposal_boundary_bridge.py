#!/usr/bin/env python3
"""
Standalone A2A Proposal-Boundary Bridge: AIGovDev/aigov-integrations <-> HEKT-NOVA v3.6.0.
"""
from __future__ import annotations

import base64
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
from hekt_nova.a2a_server import HektA2AServer
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt, verify_aer1_draft26_receipt
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.governance import verify_dispatch_boundary
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1
from hekt_nova.reconciler_audit import record_unchecked_claim, reconcile_claim_and_check

SAMPLE_AIGOV_CASES: List[Dict[str, Any]] = [
    {
        "transport": "a2a",
        "case": "approved",
        "request_id": "req-aigov-001",
        "grant_id": "grant-aigov-001",
        "grant_revision": 1,
        "result": [{"decision": "ALLOW", "decision_source": "fresh_core", "reason": "executed", "signed": True, "executed": True, "receipt": True}],
        "after": {"primary": "resolved", "other": "pending", "effects": 1},
    },
    {
        "transport": "a2a",
        "case": "unreviewed",
        "request_id": "req-aigov-002",
        "grant_id": "grant-aigov-002",
        "grant_revision": 1,
        "result": [{"decision": "DENY", "decision_source": "fresh_core", "reason": "policy_violation", "signed": False, "executed": False, "receipt": False}],
        "after": {"primary": "pending", "other": "pending", "effects": 0},
    },
    {
        "transport": "a2a",
        "case": "revoked_after_grant",
        "request_id": "req-aigov-003",
        "grant_id": "grant-aigov-revoked",
        "grant_revision": 1,
        "result": [{"decision": "ALLOW", "decision_source": "fresh_core", "reason": "authorization_revoked", "signed": True, "executed": False, "receipt": False}],
        "after": {"primary": "pending", "other": "pending", "effects": 0},
    },
]


def bridge_a2a_proposal_to_hekt_rpc(
    a2a_message_send_req: Dict[str, Any],
    *,
    caller: SignedAgentEmitter,
    grant_id: str,
    signed_body_text: str,
) -> Dict[str, Any]:
    params = a2a_message_send_req.get("params") or {}
    msg = params.get("message") or {}
    parts = msg.get("parts") or []
    data_payload = parts[0].get("data", {}) if parts and isinstance(parts[0], dict) else {}
    request_id = str(data_payload.get("request_id") or msg.get("messageId") or "req-unknown")
    task_id = f"task-{request_id}"

    signed = caller.emit_verified(
        "AUD",
        "ATTEST_ARTIFACT",
        {"claim_id": request_id, "task_id": task_id, "grant_id": grant_id},
        body=signed_body_text,
    )
    wrapped_msg = wrap_hekt_a2a_part(signed["message"], human_summary=f"Bridged A2A proposal {request_id}")
    wrapped_msg["role"] = "user"
    return {
        "jsonrpc": "2.0",
        "id": a2a_message_send_req.get("id", 1),
        "method": "tasks/send",
        "params": {"id": task_id, "message": wrapped_msg},
        "_signed_envelope": signed["message"],
    }


def run_bridge_demo() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = str(Path(tmp) / "bridge_witness_ledger.jsonl")
        nonce_db = str(Path(tmp) / "bridge_nonces.db")
        aud = "a2a-aigov-interop"

        caller = SignedAgentEmitter("aigov_proposal_bridge", key_id="aigov-bridge-k1", audience=aud)
        verifier = SignedAgentEmitter("hekt_bridge_verifier", key_id="hekt-bridge-v1", audience=aud)
        server = HektA2AServer(trusted_keys=caller.trusted_keys, expected_audience=aud)

        summary: Dict[str, Any] = {}

        # 1. Approved -> executed effect -> AER-1 "verified" + dual-signed verification
        c_app = SAMPLE_AIGOV_CASES[0]
        seed = caller.emit_verified(
            "AUD",
            "ATTEST_ARTIFACT",
            {"claim_id": c_app["request_id"], "task_id": f"task-{c_app['request_id']}", "grant_id": c_app["grant_id"]},
            body=json.dumps({"case": "approved", "decision": "ALLOW"}, sort_keys=True),
        )
        record_unchecked_claim(seed["message"], c_app["request_id"], ledger_path=ledger_path)
        reconcile_claim_and_check(seed["message"], c_app["after"], ledger_path=ledger_path)
        app_row = [json.loads(l) for l in Path(ledger_path).read_text("utf-8").splitlines() if l.strip()][-1]
        rec_app = ledger_row_to_aer1_receipt(app_row)
        canonical_text = base64.b64decode(rec_app["canonical_bytes"]).decode("utf-8")

        raw_a2a_req = {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "message/send",
            "params": {"message": {"role": "user", "messageId": c_app["request_id"], "parts": [{"kind": "data", "data": {"request_id": c_app["request_id"], "case": "approved"}}]}},
        }
        bridged_rpc = bridge_a2a_proposal_to_hekt_rpc(raw_a2a_req, caller=caller, grant_id=c_app["grant_id"], signed_body_text=canonical_text)
        prod_envelope = bridged_rpc.pop("_signed_envelope")
        rpc_resp = server.handle_rpc(bridged_rpc)
        assert rpc_resp["result"]["status"]["state"] == "completed"

        prod_hdr_sha = hashlib.sha256(prod_envelope.splitlines()[0].strip().encode("utf-8")).hexdigest()
        rec_sha = compute_aer1_receipt_sha256(rec_app)
        ver_msg = verifier.emit_verified(
            "AUD",
            "VERIFY_TRACE",
            {
                "task_id": f"task-{c_app['request_id']}",
                "approved_action": "ATTEST_ARTIFACT",
                "producer_header_sha256": prod_hdr_sha,
                "aer1_receipt_sha256": rec_sha,
            },
            body=canonical_text,
        )
        dual_ok = verify_dual_signed_hekt_and_aer1(
            prod_envelope,
            caller.public_key_hex,
            ver_msg["message"],
            verifier.public_key_hex,
            rec_app,
            trusted_verifier_keys=verifier.trusted_keys,
            expected_audience=aud,
            nonce_store=SqliteNonceStore(db_path=nonce_db),
            max_age_seconds=300,
            allowed_producer_header_keys={"claim_id", "grant_id"},
        )
        assert dual_ok["verified"] is True and verify_aer1_draft26_receipt(rec_app)["structural_verdict"] == "pass"
        summary["approved"] = {
            "aer1_verification_status": rec_app["verification_status"],
            "aer1_provenance_class": rec_app["provenance_class"],
            "dual_verified": dual_ok["verified"],
        }

        # 2. Denied (unreviewed) -> unexecuted claim -> AER-1 "not checked" + MISSING_EXTERNAL_TRACE
        c_den = SAMPLE_AIGOV_CASES[1]
        den_claim = caller.emit_verified(
            "AUD",
            "ATTEST_ARTIFACT",
            {"claim_id": c_den["request_id"], "decision": "DENY", "reason": "policy_violation"},
            body=json.dumps({"case": "unreviewed", "decision": "DENY"}, sort_keys=True),
        )
        record_unchecked_claim(den_claim["message"], c_den["request_id"], ledger_path=ledger_path)
        den_row = [json.loads(l) for l in Path(ledger_path).read_text("utf-8").splitlines() if l.strip()][-1]
        rec_den = ledger_row_to_aer1_receipt(den_row)
        assert rec_den["verification_status"] == "not checked" and rec_den["reason"] == "MISSING_EXTERNAL_TRACE"
        summary["denied_unreviewed"] = {
            "aer1_verification_status": rec_den["verification_status"],
            "aer1_provenance_class": rec_den["provenance_class"],
            "reason": rec_den["reason"],
        }

        # 3. Revoked after grant -> dispatch boundary fail-closed (-32056)
        c_rev = SAMPLE_AIGOV_CASES[2]
        rev_res = verify_dispatch_boundary(
            c_rev,
            enqueued_grant_revision=1,
            current_grant_revision=1,
            grant_id=c_rev["grant_id"],
            revoked_grant_ids=[c_rev["grant_id"]],
            kid="aigov-bridge-k1",
        )
        assert rev_res["execution_authorization"] == "blocked" and rev_res["dispatch_check"]["error_code"] == -32056
        summary["revoked_after_grant"] = {
            "execution_authorization": rev_res["execution_authorization"],
            "revoked_at_dispatch": rev_res["dispatch_check"]["revoked_at_dispatch"],
            "error_code": rev_res["dispatch_check"]["error_code"],
        }

        # 4. Replay -> rejected by SqliteNonceStore
        replay_res = verify_dual_signed_hekt_and_aer1(
            prod_envelope,
            caller.public_key_hex,
            ver_msg["message"],
            verifier.public_key_hex,
            rec_app,
            trusted_verifier_keys=verifier.trusted_keys,
            expected_audience=aud,
            nonce_store=SqliteNonceStore(db_path=nonce_db),
            max_age_seconds=300,
            allowed_producer_header_keys={"claim_id", "grant_id"},
        )
        assert replay_res["verified"] is False and replay_res["reason"] == "NONCE_REPLAY_DETECTED"
        summary["replay"] = {
            "verified": replay_res["verified"],
            "reason": replay_res["reason"],
        }

        return summary


if __name__ == "__main__":
    print(json.dumps(run_bridge_demo(), indent=2))
