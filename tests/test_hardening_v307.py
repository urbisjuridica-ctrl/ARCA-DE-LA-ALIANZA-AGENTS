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
