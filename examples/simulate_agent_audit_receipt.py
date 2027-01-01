#!/usr/bin/env python3
"""
Simulación completa de comunicación entre dos agentes con emisión de Recibo de Auditoría HEKT-NOVA (v3.6.0).
"""
from __future__ import annotations

import base64
import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
from hekt_nova.a2a_server import HektA2AServer
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt, verify_aer1_draft26_receipt
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.governance import verify_dispatch_boundary
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1
from hekt_nova.reconciler_audit import (
    record_unchecked_claim,
    reconcile_claim_and_check,
    verify_ledger_chain,
)


def run_simulation() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = str(Path(tmp) / "session_witness_ledger.jsonl")
        nonce_db = str(Path(tmp) / "session_nonces.db")
        audience = "arca-agent-simulation"

        # Identidades criptográficas Ed25519 independientes para cada agente
        agent_alpha = SignedAgentEmitter("agent_alpha_requester", key_id="alpha-ed25519-k1", audience=audience)
        agent_beta_witness = SignedAgentEmitter("agent_beta_hekt_witness", key_id="beta-witness-k1", audience=audience)
        a2a_gateway = HektA2AServer(trusted_keys=agent_alpha.trusted_keys, expected_audience=audience)

        timeline: List[Dict[str, Any]] = []

        # ------------------------------------------------------------------
        # EVENTO 1: Tarea autorizada y ejecutada con evidencia verificable
        # ------------------------------------------------------------------
        ev1_payload = json.dumps({"operation": "export_audit_bundle", "batch": "2026-12-31-A"}, sort_keys=True)
        ev1_claim = agent_alpha.emit_verified(
            "AUD",
            "ATTEST_ARTIFACT",
            {"claim_id": "evt-001", "task_id": "task-evt-001", "grant_id": "grant-active-99"},
            body=ev1_payload,
        )
        # Comprobación en el límite de ejecución (dispatch boundary)
        gate_ok = verify_dispatch_boundary(
            {
            "id": "sim-gov-1",
            "action": "execute",
            "actor": "w-hr",
            "approval": "simulated_valid",
            "workers": [
                {
                    "worker_id": "w-hr",
                    "role": "People",
                    "primary_responsibilities": ["sla_monitoring", "role_change"],
                    "utilization_pct": 75,
                    "delegated_permissions": ["DRAFT_ROLE_CHANGE", "EXECUTE_ROLE_CHANGE"],
                    "human_approval_required": True,
                }
            ],
        },
            enqueued_grant_revision=1,
            current_grant_revision=1,
            grant_id="grant-active-99",
            revoked_grant_ids=[],
            kid="alpha-ed25519-k1",
        )
        assert gate_ok["execution_authorization"] == "permitted_in_model"

        # Envío A2A al servidor receptor
        msg_1 = wrap_hekt_a2a_part(ev1_claim["message"], human_summary="Evento 1: exportación autorizada")
        msg_1["role"] = "user"
        rpc_1 = a2a_gateway.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tasks/send", "params": {"id": "task-evt-001", "message": msg_1}})
        assert rpc_1["result"]["status"]["state"] == "completed"

        # Registro Claim + Check y generación del recibo AER-1
        record_unchecked_claim(ev1_claim["message"], "evt-001", ledger_path=ledger_path)
        observed_effect = {"batch": "2026-12-31-A", "status": "exported", "records": 42}
        reconcile_claim_and_check(ev1_claim["message"], observed_effect, ledger_path=ledger_path)
        row_1 = [json.loads(l) for l in Path(ledger_path).read_text("utf-8").splitlines() if l.strip()][-1]
        aer1_receipt_1 = ledger_row_to_aer1_receipt(row_1)

        timeline.append({
            "event_id": "evt-001",
            "type": "AUTHORIZED_EXECUTION",
            "a2a_task_state": rpc_1["result"]["status"]["state"],
            "aer1_verification_status": aer1_receipt_1["verification_status"],
            "aer1_provenance_class": aer1_receipt_1["provenance_class"],
            "row_hash": aer1_receipt_1["receipt_hash"],
        })

        # ------------------------------------------------------------------
        # EVENTO 2: Acción denegada / no ejecutada (queda separada del efecto real)
        # ------------------------------------------------------------------
        ev2_claim = agent_alpha.emit_verified(
            "AUD",
            "ATTEST_ARTIFACT",
            {"claim_id": "evt-002", "decision": "DENIED", "reason": "scope_exceeded"},
            body=json.dumps({"operation": "delete_archive", "status": "denied"}, sort_keys=True),
        )
        record_unchecked_claim(ev2_claim["message"], "evt-002", ledger_path=ledger_path)
        row_2 = [json.loads(l) for l in Path(ledger_path).read_text("utf-8").splitlines() if l.strip()][-1]
        aer1_receipt_2 = ledger_row_to_aer1_receipt(row_2)

        timeline.append({
            "event_id": "evt-002",
            "type": "DENIED_UNEXECUTED_CLAIM",
            "aer1_verification_status": aer1_receipt_2["verification_status"],
            "aer1_provenance_class": aer1_receipt_2["provenance_class"],
            "reason": aer1_receipt_2["reason"],
            "row_hash": aer1_receipt_2["receipt_hash"],
        })

        # ------------------------------------------------------------------
        # EVENTO 3: Revocación en vuelo detectada antes de ejecutar (-32056)
        # ------------------------------------------------------------------
        gate_revoked = verify_dispatch_boundary(
            {
            "id": "sim-gov-1",
            "action": "execute",
            "actor": "w-hr",
            "approval": "simulated_valid",
            "workers": [
                {
                    "worker_id": "w-hr",
                    "role": "People",
                    "primary_responsibilities": ["sla_monitoring", "role_change"],
                    "utilization_pct": 75,
                    "delegated_permissions": ["DRAFT_ROLE_CHANGE", "EXECUTE_ROLE_CHANGE"],
                    "human_approval_required": True,
                }
            ],
        },
            enqueued_grant_revision=1,
            current_grant_revision=1,
            grant_id="grant-revoked-77",
            revoked_grant_ids=["grant-revoked-77"],
            kid="alpha-ed25519-k1",
        )
        timeline.append({
            "event_id": "evt-003",
            "type": "IN_FLIGHT_REVOCATION_BLOCKED",
            "execution_authorization": gate_revoked["execution_authorization"],
            "revoked_at_dispatch": gate_revoked["dispatch_check"]["revoked_at_dispatch"],
            "jsonrpc_error_code": gate_revoked["dispatch_check"]["error_code"],
        })

        # ------------------------------------------------------------------
        # EVENTO 4: Intento de repetición (Replay) bloqueado por NonceStore
        # ------------------------------------------------------------------
        canonical_text_1 = base64.b64decode(aer1_receipt_1["canonical_bytes"]).decode("utf-8")
        signed_1 = agent_alpha.emit_verified(
            "AUD",
            "ATTEST_ARTIFACT",
            {"claim_id": "evt-001", "task_id": "task-evt-001", "grant_id": "grant-active-99"},
            body=canonical_text_1,
        )
        prod_hdr_sha = hashlib.sha256(signed_1["message"].splitlines()[0].strip().encode("utf-8")).hexdigest()
        rec_sha = compute_aer1_receipt_sha256(aer1_receipt_1)
        witness_attestation = agent_beta_witness.emit_verified(
            "AUD",
            "VERIFY_TRACE",
            {
                "task_id": "task-evt-001",
                "approved_action": "ATTEST_ARTIFACT",
                "producer_header_sha256": prod_hdr_sha,
                "aer1_receipt_sha256": rec_sha,
            },
            body=canonical_text_1,
        )

        # Primera verificación válida (consume el nonce)
        first_verify = verify_dual_signed_hekt_and_aer1(
            signed_1["message"],
            agent_alpha.public_key_hex,
            witness_attestation["message"],
            agent_beta_witness.public_key_hex,
            aer1_receipt_1,
            trusted_verifier_keys=agent_beta_witness.trusted_keys,
            expected_audience=audience,
            nonce_store=SqliteNonceStore(db_path=nonce_db),
            max_age_seconds=300,
            allowed_producer_header_keys={"claim_id", "grant_id"},
        )
        assert first_verify["verified"] is True

        # Segunda entrega idéntica -> REPLAY detectado
        replay_attempt = verify_dual_signed_hekt_and_aer1(
            signed_1["message"],
            agent_alpha.public_key_hex,
            witness_attestation["message"],
            agent_beta_witness.public_key_hex,
            aer1_receipt_1,
            trusted_verifier_keys=agent_beta_witness.trusted_keys,
            expected_audience=audience,
            nonce_store=SqliteNonceStore(db_path=nonce_db),
            max_age_seconds=300,
            allowed_producer_header_keys={"claim_id", "grant_id"},
        )
        timeline.append({
            "event_id": "evt-004",
            "type": "REPLAY_ATTEMPT_BLOCKED",
            "verified": replay_attempt["verified"],
            "reason": replay_attempt["reason"],
        })

        # Verificación íntegra de toda la cadena SHA-256 del ledger
        chain_check = verify_ledger_chain(ledger_path)

        return {
            "audit_session_summary": {
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "hekt_nova_version": "3.6.0",
                "requester_agent": {"name": "agent_alpha_requester", "kid": "alpha-ed25519-k1"},
                "witness_agent": {"name": "agent_beta_hekt_witness", "kid": "beta-witness-k1"},
                "ledger_chain_integrity": chain_check,
                "events_recorded": timeline,
            },
            "primary_aer1_audit_receipt": aer1_receipt_1,
            "offline_dual_signature_verdict": first_verify,
        }


if __name__ == "__main__":
    print(json.dumps(run_simulation(), indent=2, ensure_ascii=False))
