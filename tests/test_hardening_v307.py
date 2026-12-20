import json
from pathlib import Path
from hekt_nova.crypto_signer import ED25519_L, generate_keypair, sign_header_payload, verify_header_signature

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

def test_trust_bundle_revocation_non_retroactive():
    tb = json.loads(Path("trust_bundle.json").read_text(encoding="utf-8"))
    assert tb["keys"]["custody-k2"]["status"] == "revoked"
    assert tb["keys"]["custody-k2"]["retroactive_invalidation"] is False
    assert tb["keys"]["custody-k3"]["status"] == "active"
