from __future__ import annotations
import hashlib, json, tempfile, time
from pathlib import Path
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_signed_hekt_and_aer1

def run_pilot() -> None:
    work = Path(tempfile.mkdtemp(prefix="hekt_swarm_"))
    nonce_db = SqliteNonceStore(str(work / "nonces.sqlite3"), retention_seconds=1800)
    ledger_path = work / "swarm_witness_ledger.jsonl"

    worker = SignedAgentEmitter("worker-agent", key_id="worker-k1", audience="swarm-pilot")
    auditor = SignedAgentEmitter("auditor-agent", key_id="auditor-k2", audience="swarm-audit")

    print(f"=== HEKT-NOVA v3.0.11 Mini-Swarm Pilot (dir={work}) ===")
    body = json.dumps({"task": "summarize_eu_ai_act_art12", "risk": "low"}, sort_keys=True)
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="worker-agent", tool_version="3.0.11", tool_scope="swarm-pilot", provenance_class="LOGGED BY AGENT", verification_status="verified")
    rec_sha = compute_aer1_receipt_sha256(rec)
    msg = worker.emit_verified("AUD", "PROPOSE_ACTION", {"task_id": "T-01", "aer1_receipt_sha256": f"sha256:{rec_sha}"}, body=body)["message"]
    t0 = time.perf_counter()
    v1 = verify_signed_hekt_and_aer1(msg, worker.public_key_hex, rec, expected_audience="swarm-pilot", max_age_seconds=300, nonce_store=nonce_db)
    ms = (time.perf_counter() - t0) * 1000
    print(f"[1] Valid handoff: verified={v1['verified']} ({v1['reason']}) | {ms:.2f} ms")

    v2 = verify_signed_hekt_and_aer1(msg, worker.public_key_hex, rec, expected_audience="swarm-pilot", max_age_seconds=300, nonce_store=nonce_db)
    print(f"[2] Replay attack: verified={v2['verified']} ({v2['reason']})")

    tampered_rec = dict(rec, provenance_class="EXECUTED BY TRUSTED AUDITOR")
    v3 = verify_signed_hekt_and_aer1(msg, worker.public_key_hex, tampered_rec, expected_audience="swarm-pilot", max_age_seconds=300)
    print(f"[3] Forged receipt: verified={v3['verified']} ({v3['reason']})")

    entry = {"seq": 1, "prev_hash": "0" * 64, "task_id": "T-01", "worker_kid": "worker-k1", "auditor_kid": "auditor-k2", "aer1_receipt_sha256": v1["aer1_receipt_sha256"], "verdict": "MATCH"}
    entry["entry_hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()
    ledger_path.write_text(json.dumps(entry) + "\n", "utf-8")
    print(f"[4] Witness ledger sealed: seq=1 entry_hash={entry['entry_hash'][:16]}...")

if __name__ == "__main__":
    run_pilot()
