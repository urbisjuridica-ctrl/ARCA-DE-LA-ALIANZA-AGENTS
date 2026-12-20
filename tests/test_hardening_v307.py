import json
from pathlib import Path
from hekt_nova.crypto_signer import ED25519_L, generate_keypair, sign_header_payload, verify_header_signature
from hekt_nova.a2a_server import hekt_reason_to_jsonrpc_code
from hekt_nova.hekt_external_verifier import evaluate_trust_bundle_key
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

def test_trust_bundle_runtime_evaluation():
    # Antes de revocacion (2026-12-19) -> active
    pre = evaluate_trust_bundle_key("custody-k2", 1797670849)
    assert pre["key_standing_at_check"] == "active"
    assert len(pre["trust_bundle_sha256"]) == 64
    # Despues de revocacion (2026-12-20T11:10:00Z) -> revoked
    post = evaluate_trust_bundle_key("custody-k2", 1797765048)
    assert post["key_standing_at_check"] == "revoked"
    # Clave activa k3 -> active
    k3 = evaluate_trust_bundle_key("custody-k3", 1797765048)
    assert k3["key_standing_at_check"] == "active"

def test_locked_append_line_writes_atomically(tmp_path):
    f = tmp_path / "ledger.jsonl"
    _locked_append_line(f, '{"record_hash":"abc"}\n')
    assert f.read_text(encoding="utf-8").strip() == '{"record_hash":"abc"}'
