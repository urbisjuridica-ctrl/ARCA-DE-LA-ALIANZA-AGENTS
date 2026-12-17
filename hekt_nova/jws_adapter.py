import base64
import json
from typing import Any, Dict, Optional, Set
from hekt_nova.hekt_external_verifier import parse_hekt_header, verify_message, canonicalize_text_bytes

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

def _b64url_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)

def ed25519_pubkey_to_jwk(pub_hex: str, kid: str) -> Dict[str, str]:
    raw = bytes.fromhex(pub_hex)
    if len(raw) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes")
    return {"kty": "OKP", "crv": "Ed25519", "kid": kid, "use": "sig", "x": _b64url_encode(raw)}

def hekt_to_detached_jws(signed_hekt_message: str) -> Dict[str, Any]:
    lines = signed_hekt_message.replace("\r\n", "\n").split("\n", 1)
    parsed, err = parse_hekt_header(lines[0])
    if err or not parsed or "sig" not in parsed.fields:
        raise ValueError(f"Invalid or unsigned HEKT-NOVA header: {err or 'MISSING_SIG'}")
    kid = parsed.fields.get("kid", "default")
    sig_bytes = bytes.fromhex(parsed.fields["sig"])
    protected = {"alg": "EdDSA", "crv": "Ed25519", "kid": kid, "typ": "application/hekt-nova+jws"}
    protected_b64 = _b64url_encode(json.dumps(protected, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig_b64 = _b64url_encode(sig_bytes)
    return {"jws_detached": f"{protected_b64}..{sig_b64}", "protected": protected, "payload": signed_hekt_message}

def verify_detached_jws_hekt(
    jws_detached: str,
    hekt_payload: str,
    trusted_keys: Dict[str, str],
    expected_audience: Optional[str] = None,
    nonce_store: Optional[object] = None,
    seen_nonces: Optional[Set[str]] = None,
    max_clock_skew: int = 300,
):
    parts = jws_detached.split(".")
    if len(parts) != 3 or parts[1] != "":
        raise ValueError("MALFORMED_DETACHED_JWS")
    protected = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
    if protected.get("alg") != "EdDSA" or protected.get("crv") != "Ed25519":
        raise ValueError("UNSUPPORTED_JWS_ALGORITHM")
    lines = hekt_payload.replace("\r\n", "\n").split("\n", 1)
    parsed, err = parse_hekt_header(lines[0])
    if err or not parsed:
        raise ValueError(f"INVALID_HEKT_PAYLOAD:{err}")
    if parsed.fields.get("kid") != protected.get("kid"):
        raise ValueError("JWS_KID_MISMATCH")
    if _b64url_decode(parts[2]).hex() != parsed.fields.get("sig", "").lower():
        raise ValueError("JWS_SIGNATURE_MISMATCH")
    body = lines[1] if len(lines) > 1 else ""
    return verify_message(
        hekt_payload,
        canonical_bytes=canonicalize_text_bytes(body) if body else None,
        trusted_keys=trusted_keys,
        expected_audience=expected_audience,
        nonce_store=nonce_store,
        seen_nonces=seen_nonces,
        max_clock_skew=max_clock_skew,
    )


def sign_rfc7515_detached_jws(payload_str: str, kid: str, priv_hex: str) -> dict:
    import base64, json
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    b64u = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
    hdr = json.dumps({"alg": "EdDSA", "crv": "Ed25519", "kid": kid, "typ": "application/hekt-nova+jws"}, separators=(",", ":")).encode("utf-8")
    si = f"{b64u(hdr)}.{b64u(payload_str.encode('utf-8'))}".encode("ascii")
    sig = b64u(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex)).sign(si))
    return {"signing_input": si.decode("ascii"), "detached_jws": f"{b64u(hdr)}..{sig}"}


def sign_rfc7515_detached_jws(payload_str: str, kid: str, priv_hex: str) -> dict:
    import base64, json
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    b64u = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
    hdr = json.dumps({"alg": "EdDSA", "crv": "Ed25519", "kid": kid, "typ": "application/hekt-nova+jws"}, separators=(",", ":")).encode("utf-8")
    si = f"{b64u(hdr)}.{b64u(payload_str.encode())}".encode("ascii")
    sig = b64u(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex)).sign(si))
    return {"signing_input": si.decode("ascii"), "detached_jws": f"{b64u(hdr)}..{sig}"}
