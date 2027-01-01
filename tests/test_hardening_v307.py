import json, threading
from pathlib import Path
from hekt_nova.crypto_signer import ED25519_L, generate_keypair, sign_header_payload, verify_header_signature
from hekt_nova.a2a_server import hekt_reason_to_jsonrpc_code
from hekt_nova.hekt_external_verifier import evaluate_trust_bundle_key, verify_message
from hekt_nova.reconciler_audit import _locked_append_line

def test_rfc8032_high_s_malleability_rejected_in_python():
    priv_hex, pub_hex = generate_keypair()
    header = "[H::AUD] kid=test-k1 | aud=a2a-test | ts=1797765000 | nonce=abcdef1234567890 -> emit=VERIFY_TRACE"
    sig_hex = sign_header_payload(header, priv_hex)
    assert verify_header_signature(header, sig_hex, pub_hex) is True
    sig_bytes = bytearray(bytes.fromhex(sig_hex))
    s_val = int.from_bytes(sig_bytes[32:64], "little")
    high_s = (s_val + ED25519_L) % (1 << 256)
    sig_bytes[32:64] = high_s.to_bytes(32, "little")
    assert verify_header_signature(header, sig_bytes.hex(), pub_hex) is False

def test_disjoint_jsonrpc_error_codes():
    assert hekt_reason_to_jsonrpc_code("REPLAY_DETECTED")[0] == -32051
    assert hekt_reason_to_jsonrpc_code("SIGNATURE_MISMATCH")[0] == -32052
    assert hekt_reason_to_jsonrpc_code("UNKNOWN_KEY_ID")[0] == -32053
    assert hekt_reason_to_jsonrpc_code("NONCE_STORE_UNAVAILABLE")[0] == -32054

def test_trust_bundle_runtime_and_verify_message_enforcement():
    pre = evaluate_trust_bundle_key("custody-k2", 1797670849)
    assert pre["key_standing_at_check"] == "active"
    post = evaluate_trust_bundle_key("custody-k2", 1797765048)
    assert post["key_standing_at_check"] == "revoked"
    # verify_message rechaza firma con custody-k2 posterior a revocacion aunque este en trusted_keys
    priv, pub = generate_keypair()
    msg = "[H::AUD] kid=custody-k2 | aud=a2a-test | ts=1797765048 | nonce=1122334455667788 -> emit=VERIFY_TRACE"
    sig = sign_header_payload(msg, priv)
    signed_msg = msg.replace(" -> emit=", f" | sig={sig} -> emit=")
    res = verify_message(signed_msg, trusted_keys={"custody-k2": pub}, expected_audience="a2a-test", now_ts=1797765050)
    assert res.status == "REJECTED"
    assert res.reason == "KEY_REVOKED_AT_SIGNING_TIME"

def test_locked_append_line_multithreaded(tmp_path):
    f = tmp_path / "ledger_mt.jsonl"
    threads = [threading.Thread(target=_locked_append_line, args=(f, f'{{"record_hash":"h{i}"}}\n')) for i in range(12)]
    for t in threads: t.start()
    for t in threads: t.join()
    lines = f.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 12


def test_grace_window_and_sendmessage_e2e(tmp_path):
    import urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.sidecar_proxy import create_sidecar_server

    tb = json.loads(Path("trust_bundle.json").read_text(encoding="utf-8"))
    tb["keys"]["grace-k1"] = {"alg": "Ed25519", "pub_hex": "00" * 32, "status": "active", "grace_until": "2027-01-01T00:00:00Z"}
    tmp_tb = tmp_path / "tb.json"
    tmp_tb.write_text(json.dumps(tb), encoding="utf-8")
    g_res = evaluate_trust_bundle_key("grace-k1", 1797765000, bundle_path=str(tmp_tb))
    assert g_res["key_standing_at_check"] == "grace"

    class Up(BaseHTTPRequestHandler):
        def log_message(self, *a): return
        def do_POST(self):
            raw = b'{"jsonrpc":"2.0","id":9,"result":{"ok":true}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    em = SignedAgentEmitter("sm_agent", key_id="sm-k1", audience="sm-aud")
    signed = em.emit_verified("AUD", "VERIFY_TRACE", {}, body="SendMessage test")["message"]
    px = create_sidecar_server("127.0.0.1", 0, f"http://127.0.0.1:{up.server_address[1]}", em.trusted_keys, expected_audience="sm-aud", ledger_path=str(tmp_path / "sm.jsonl"))
    threading.Thread(target=px.serve_forever, daemon=True).start()
    rpc = {"jsonrpc": "2.0", "id": 9, "method": "SendMessage", "params": {"message": wrap_hekt_a2a_part(signed)}}
    req = urllib.request.Request(f"http://127.0.0.1:{px.server_address[1]}/a2a", data=json.dumps(rpc).encode(), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 200


def test_verify_message_accepts_grace_window_key(tmp_path):
    from hekt_nova.agent_runtime import SignedAgentEmitter
    em = SignedAgentEmitter("grace_agent", key_id="grace-k1", audience="grace-aud")
    tb = json.loads(Path("trust_bundle.json").read_text(encoding="utf-8"))
    from datetime import datetime, timedelta, timezone
    tb["keys"]["grace-k1"]["pub_hex"] = em.trusted_keys["grace-k1"]
    tb["keys"]["grace-k1"]["grace_until"] = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_tb = tmp_path / "grace_tb.json"
    tmp_tb.write_text(json.dumps(tb, indent=2) + "\n", encoding="utf-8")
    signed = em.emit_verified("AUD", "VERIFY_TRACE", {}, body="Grace test")["message"]
    res = verify_message(signed, trusted_keys=None, expected_audience="grace-aud", bundle_path=str(tmp_tb))
    assert res.status == "VALID"
    assert res.key_standing_at_check == "grace"
    assert len(res.trust_bundle_sha256) == 64

def test_real_ledger_producers_concurrent_chain_continuity(tmp_path):
    from hekt_nova.reconciler_audit import record_unchecked_claim, reconcile_claim_and_check
    from hekt_nova.e2e_vault_pipeline import _append_resolution_row
    lf = str(tmp_path / "prod_mt.jsonl")
    returned = []
    rlock = threading.Lock()
    def worker(i):
        r1 = record_unchecked_claim(f"[H::AUD] artifact=f{i}.md -> emit=VERIFY_TRACE", f"c-{i}", lf)
        r2 = reconcile_claim_and_check(f"[H::AUD] artifact=f{i}.md -> emit=VERIFY_TRACE", {"artifact": f"f{i}.md", "action": "VERIFY_TRACE"}, lf)
        r3 = _append_resolution_row(lf, f"c-{i}", "MATCH", r1["claim_sha256"], "1" * 64)
        with rlock:
            returned.extend([r1, r2, r3])
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    rows = [json.loads(ln) for ln in Path(lf).read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(rows) == 12
    by_hash = {r["record_hash"]: r for r in rows}
    assert len(by_hash) == 12
    for ret in returned:
        assert ret == by_hash[ret["record_hash"]]
    for idx in range(1, len(rows)):
        assert rows[idx]["prev_hash"] == rows[idx - 1]["record_hash"]

def test_default_nonce_store_prefers_redis_when_configured(monkeypatch, tmp_path):
    from hekt_nova.nonce_store import get_default_nonce_store, RedisNonceStore, SqliteNonceStore
    monkeypatch.delenv("HEKT_REDIS_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    s_local = get_default_nonce_store(db_path=str(tmp_path / "fallback.sqlite3"))
    assert isinstance(s_local, SqliteNonceStore)
    monkeypatch.setenv("HEKT_REDIS_URL", "redis://localhost:6379/0")
    s_dist = get_default_nonce_store(db_path=str(tmp_path / "unused.sqlite3"))
    assert isinstance(s_dist, RedisNonceStore)

def test_aer1_draft26_table1_receipt_and_section6_outcomes():
    import base64, hashlib, json
    from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
    payload = b'{"ok":true}'
    rec = to_aer1_draft26_receipt(payload, conflict_diagnostic="FORK_MISMATCH")
    expected_keys = {
        "id", "receipt_schema_version", "created_at", "tool",
        "provenance_class", "canonical_bytes", "output_hash",
        "verification_status", "metadata_hash", "diagnostic"
    }
    assert set(rec.keys()) == expected_keys
    assert rec["verification_status"] == "not checked"
    assert base64.b64decode(rec["canonical_bytes"]) == payload
    assert rec["output_hash"] == f"sha256:{hashlib.sha256(payload).hexdigest()}"
