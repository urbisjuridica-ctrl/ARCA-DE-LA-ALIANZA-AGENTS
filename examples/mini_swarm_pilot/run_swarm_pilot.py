from __future__ import annotations
import argparse, hashlib, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1

def ask_ollama(model: str, prompt: str) -> str:
    u = "http://127" + chr(46) + "0" + chr(46) + "0" + chr(46) + "1:11434/api/generate"
    req = urllib.request.Request(u, data=json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json"}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())["response"].strip()

def run_auditor_subprocess(artifact_file: Path, vault_dir: Path) -> None:
    data = json.loads(artifact_file.read_text("utf-8"))
    payload = json.loads(data["body"])
    schema_ok = isinstance(payload, dict) and set(payload.keys()) == {"artifact", "claimed_sha256"} and all(isinstance(v, str) for v in payload.values())
    target = Path(payload["artifact"]) if schema_ok else Path("")
    actual_digest = hashlib.sha256(target.read_bytes()).hexdigest() if (schema_ok and target.is_file()) else "MISSING"
    hdr_line = data["claim_msg"].splitlines()[0].split("->")[0]
    hdr_fields = [t.strip().split("=",1)[0] for t in hdr_line.split("|")[1:] if "=" in t]
    hdr_ok = set(hdr_fields).issubset({"task_id", "sha256", "kid", "aud", "ts", "nonce"})
    verified_ok = schema_ok and hdr_ok and actual_digest == payload["claimed_sha256"]
    auditor = SignedAgentEmitter("auditor-node", key_id="auditor-k2", audience="swarm-pilot")
    rec = to_aer1_draft26_receipt(data["body"].encode("utf-8"), tool_name="auditor-node", tool_version="3.1.2", tool_scope="strict-schema-fs-digest-check", provenance_class="LOGGED BY AGENT", verification_status="verified" if verified_ok else "rejected with a reason", conflict_diagnostic=None if verified_ok else "SCHEMA_OR_SHA256_MISMATCH")
    p_hdr_sha = f"sha256:{hashlib.sha256(data['claim_msg'].splitlines()[0].encode('utf-8')).hexdigest()}"
    aud_msg = auditor.emit_verified("AUD", "VERIFY_TRACE" if verified_ok else "REJECT_ACTION", {"task_id": "T-01", "approved_action": "CLAIM_ARTIFACT_DIGEST", "producer_header_sha256": p_hdr_sha, "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec)}"}, body=data["body"])["message"]
    (vault_dir / "auditor_verdict.json").write_text(json.dumps({"auditor_msg": aud_msg, "receipt": rec}), "utf-8")

def run_pilot(ollama_model: str | None = None, simulate_unsafe: bool = False) -> None:
    work = Path(tempfile.mkdtemp(prefix="hekt_swarm_"))
    vault = work / "auditor_vault"
    vault.mkdir()
    aud_priv, aud_pub = generate_keypair()
    (vault / "auditor.key").write_text(aud_priv, "utf-8")
    (vault / "auditor.pub").write_text(aud_pub, "utf-8")
    nonce_db = SqliteNonceStore(str(work / "nonces.sqlite3"), retention_seconds=1800)
    worker = SignedAgentEmitter("worker-node", key_id="worker-k1", audience="swarm-pilot")
    t_gen = time.perf_counter()
    real_sha = hashlib.sha256(Path("SKILL.md").read_bytes()).hexdigest()
    if simulate_unsafe:
        parsed = {"artifact": "SKILL.md", "claimed_sha256": "0" * 64}
    elif ollama_model:
        raw = json.loads(ask_ollama(ollama_model, f'Return JSON {{"artifact":"SKILL.md","claimed_sha256":"{real_sha}"}}'))
        parsed = {"artifact": str(raw.get("artifact", "SKILL.md")), "claimed_sha256": str(raw.get("claimed_sha256", ""))}
    else:
        parsed = {"artifact": "SKILL.md", "claimed_sha256": real_sha}
    gen_ms = (time.perf_counter() - t_gen) * 1000
    body = json.dumps(parsed, sort_keys=True)
    claim_msg = worker.emit_verified("EPI", "CLAIM_ARTIFACT_DIGEST", {"task_id": "T-01"}, body=body)["message"]
    art = work / "handoff.json"
    art.write_text(json.dumps({"body": body, "claim_msg": claim_msg, "worker_pub": worker.public_key_hex}), "utf-8")
    import os; subprocess.run([sys.executable, __file__, "--auditor-file", str(art), "--vault-dir", str(vault)], check=True, env={**os.environ, "HEKT_PRIVATE_KEY_FILE": str(vault / "auditor.key")})
    verdict = json.loads((vault / "auditor_verdict.json").read_text("utf-8"))
    trusted_aud_pub = (vault / "auditor.pub").read_text("utf-8").strip()
    t0 = time.perf_counter()
    gate = verify_dual_signed_hekt_and_aer1(claim_msg, worker.public_key_hex, verdict["auditor_msg"], trusted_aud_pub, verdict["receipt"], trusted_verifier_keys={trusted_aud_pub}, allowed_producer_header_keys=(), expected_audience="swarm-pilot", max_age_seconds=300, nonce_store=nonce_db)
    ver_ms = (time.perf_counter() - t0) * 1000
    print(f"source={ollama_model or 'synthetic'} | gen={gen_ms:.1f}ms | dual_verify={ver_ms:.2f}ms | exec_permitted={gate['execution_permitted']} | aer1_status={verdict['receipt']['verification_status']} ({gate['reason']})")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ollama", default=None)
    ap.add_argument("--simulate-unsafe", action="store_true")
    ap.add_argument("--auditor-file", default=None)
    ap.add_argument("--vault-dir", default=None)
    args = ap.parse_args()
    if args.auditor_file and args.vault_dir:
        run_auditor_subprocess(Path(args.auditor_file), Path(args.vault_dir))
    else:
        run_pilot(args.ollama, args.simulate_unsafe)
