from __future__ import annotations
import argparse, hashlib, json, tempfile, time, urllib.request
from pathlib import Path
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_signed_hekt_and_aer1

def ask_ollama(model: str, prompt: str) -> str:
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())["response"].strip()

def run_pilot(ollama_model: str | None = None) -> None:
    work = Path(tempfile.mkdtemp(prefix="hekt_swarm_"))
    nonce_db = SqliteNonceStore(str(work / "nonces.sqlite3"), retention_seconds=1800)
    worker = SignedAgentEmitter("worker-agent", key_id="worker-k1", audience="swarm-pilot")
    t_gen = time.perf_counter()
    if ollama_model:
        raw = ask_ollama(ollama_model, 'Return JSON with keys "task" and "risk" (must be "low") for EU AI Act Art. 12 summary.')
        parsed = json.loads(raw)
        if parsed.get("risk") != "low":
            raise ValueError(f"POLICY_BLOCKED_UNSAFE_RISK:{parsed}")
        body = json.dumps(parsed, sort_keys=True)
    else:
        body = json.dumps({"task": "summarize_eu_ai_act_art12", "risk": "low"}, sort_keys=True)
    gen_ms = (time.perf_counter() - t_gen) * 1000
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name=ollama_model or "worker-agent", tool_version="3.0.11", tool_scope="swarm-pilot", provenance_class="LOGGED BY AGENT", verification_status="verified")
    msg = worker.emit_verified("AUD", "PROPOSE_ACTION", {"task_id": "T-01", "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec)}"}, body=body)["message"]
    t0 = time.perf_counter()
    v1 = verify_signed_hekt_and_aer1(msg, worker.public_key_hex, rec, expected_audience="swarm-pilot", max_age_seconds=300, nonce_store=nonce_db)
    ver_ms = (time.perf_counter() - t0) * 1000
    print(f"source={ollama_model or 'synthetic'} | gen={gen_ms:.1f}ms | verify={ver_ms:.2f}ms | verified={v1['verified']} ({v1['reason']})")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ollama", default=None, help="Ollama model name (e.g. llama3.2)")
    run_pilot(ap.parse_args().ollama)
