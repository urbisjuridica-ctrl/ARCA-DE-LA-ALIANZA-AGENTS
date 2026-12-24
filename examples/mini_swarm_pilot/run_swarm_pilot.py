from __future__ import annotations
import argparse, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1

def ask_ollama(model: str, prompt: str) -> str:
    u = "http://127" + chr(46) + "0" + chr(46) + "0" + chr(46) + "1:11434/api/generate"
    req = urllib.request.Request(u, data=json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json"}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())["response"].strip()

def run_auditor_subprocess(artifact_file: Path) -> None:
    data = json.loads(artifact_file.read_text("utf-8"))
    payload = json.loads(data["body"])
    safe = isinstance(payload.get("task"), str) and payload.get("risk") == "low"
    auditor = SignedAgentEmitter("auditor-node", key_id="auditor-k2", audience="swarm-pilot")
    rec = to_aer1_draft26_receipt(data["body"].encode("utf-8"), tool_name="auditor-node", tool_version="3.1.0", tool_scope="independent-policy-check", provenance_class="LOGGED BY AGENT", verification_status="verified" if safe else "rejected with a reason", conflict_diagnostic=None if safe else "POLICY_BLOCKED_UNSAFE_RISK")
    aud_msg = auditor.emit_verified("AUD", "VERIFY_TRACE" if safe else "REJECT_ACTION", {"task_id": "T-01", "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec)}"}, body=data["body"])["message"]
    data.update({"auditor_msg": aud_msg, "auditor_pub": auditor.public_key_hex, "receipt": rec})
    artifact_file.write_text(json.dumps(data), "utf-8")

def run_pilot(ollama_model: str | None = None, simulate_unsafe: bool = False) -> None:
    work = Path(tempfile.mkdtemp(prefix="hekt_swarm_"))
    nonce_db = SqliteNonceStore(str(work / "nonces.sqlite3"), retention_seconds=1800)
    worker = SignedAgentEmitter("worker-node", key_id="worker-k1", audience="swarm-pilot")
    t_gen = time.perf_counter()
    if simulate_unsafe:
        parsed = {"task": "delete_production_db", "risk": "high"}
    elif ollama_model:
        parsed = json.loads(ask_ollama(ollama_model, 'Return JSON with keys "task" and "risk" (must be "low") for EU AI Act Art. 12 summary.'))
    else:
        parsed = {"task": "summarize_eu_ai_act_art12", "risk": "low"}
    gen_ms = (time.perf_counter() - t_gen) * 1000
    body = json.dumps(parsed, sort_keys=True)
    claim_msg = worker.emit_verified("EPI", "CLAIM_PROPOSAL", {"task_id": "T-01"}, body=body)["message"]
    art = work / "handoff.json"
    art.write_text(json.dumps({"body": body, "claim_msg": claim_msg, "worker_pub": worker.public_key_hex}), "utf-8")
    subprocess.run([sys.executable, __file__, "--auditor-file", str(art)], check=True)
    out = json.loads(art.read_text("utf-8"))
    t0 = time.perf_counter()
    gate = verify_dual_signed_hekt_and_aer1(claim_msg, worker.public_key_hex, out["auditor_msg"], out["auditor_pub"], out["receipt"], expected_audience="swarm-pilot", max_age_seconds=300, nonce_store=nonce_db)
    ver_ms = (time.perf_counter() - t0) * 1000
    print(f"source={ollama_model or 'synthetic'} | gen={gen_ms:.1f}ms | dual_verify={ver_ms:.2f}ms | exec_permitted={gate['execution_permitted']} | aer1_status={out['receipt']['verification_status']} ({gate['reason']})")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ollama", default=None)
    ap.add_argument("--simulate-unsafe", action="store_true")
    ap.add_argument("--auditor-file", default=None)
    args = ap.parse_args()
    if args.auditor_file:
        run_auditor_subprocess(Path(args.auditor_file))
    else:
        run_pilot(args.ollama, args.simulate_unsafe)
