import json, tempfile
from pathlib import Path
from hekt_nova.a2a_bridge import build_a2a_agent_card, verify_a2a_handoff
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt, verify_aer1_draft26_receipt
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.crypto_signer import generate_keypair
from hekt_nova.hekt_external_verifier import sha256_canonical_json
from hekt_nova.mcp_server import handle_rpc
from hekt_nova.reconciler_audit import create_ledger_checkpoint, reconcile_claim_and_check, record_unchecked_claim, verify_ledger_against_checkpoint

def run_production_e2e_flow(work_dir: Path) -> dict:
    lp, cp_path = str(work_dir / "ledger.jsonl"), str(work_dir / "cp.json")
    card = build_a2a_agent_card("Arca-Audit-Worker", "Verifiable A2A + MCP worker (HEKT-NOVA v3.6.0)", "https://example.org")
    em = SignedAgentEmitter("producer-node", key_id="prod-k1", audience="arca-prod")
    tid, gid, cid, payload = "task-prod-2026-01", "grant-eu-art12-99", "claim-prod-001", {"artifact": "report.json", "status": "ok"}
    phash = sha256_canonical_json(payload)
    env = em.emit_verified(domain="AUD", fields={"claim_id": cid, "task_id": tid, "grant_id": gid, "declared_action": "VERIFY_TRACE", "artifact_hash": phash}, action="VERIFY_TRACE", body=json.dumps(payload, sort_keys=True))
    req = {"jsonrpc": "2.0", "id": "rpc-101", "method": "tasks/send", "params": {"taskId": tid, "grant_id": gid}}
    res = {"jsonrpc": "2.0", "id": "rpc-101", "result": {"taskId": tid, "status": {"state": "completed"}, "output": payload}}
    ho = verify_a2a_handoff(req, res, expected_task_id=tid, expected_result_hash=f"sha256:{sha256_canonical_json(res)}", nonce="nonce-e2e-101", seen_nonces=set())
    record_unchecked_claim(env["message"].splitlines()[0], claim_id=cid, ledger_path=lp)
    rec = reconcile_claim_and_check(env["message"].splitlines()[0], {"observed_action": "VERIFY_TRACE", "artifact_hash": phash}, ledger_path=lp)
    priv, pub = generate_keypair()
    cp = create_ledger_checkpoint(lp, signer_priv_key_hex=priv, signer_kid="auditor-cp-k1", checkpoint_path=cp_path)
    cp_ok, _ = verify_ledger_against_checkpoint(lp, checkpoint=cp, trusted_keys={"auditor-cp-k1": pub})
    mcp = json.loads(handle_rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "query_correlated_ledger", "arguments": {"ledger_path": lp, "task_id": tid, "grant_id": gid}}})["result"]["content"][0]["text"])
    aer1 = ledger_row_to_aer1_receipt(mcp["rows"][-1])
    assert env["status"] == "VALID" and bool(ho.get("ok") or ho.get("verified") or ho.get("status") == "VALID") and rec["verdict"] == "MATCH" and cp_ok and mcp["count"] == 2 and aer1.get("verification_status") == "verified" and aer1.get("task_id") == tid
    return {"agent_card": card["name"], "handoff_valid": bool(ho.get("ok") or ho.get("verified") or ho.get("status") == "VALID"), "verdict": rec["verdict"], "checkpoint_rows": cp["rows"], "mcp_count": mcp["count"], "aer1_status": aer1["verification_status"], "task_id": aer1.get("task_id"), "grant_id": aer1.get("grant_id")}

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run_production_e2e_flow(Path(tmp)), indent=2))
