import os
from typing import Any, Callable, Dict, Optional, Set, Tuple
from hekt_nova.hekt_external_verifier import parse_hekt_header, verify_message, canonicalize_text_bytes
from hekt_nova.agent_runtime import SignedAgentEmitter

try:
    import oqs  # type: ignore
    HAS_LIBOQS = True
except Exception:
    oqs = None
    HAS_LIBOQS = False

class HybridPqcBackend:
    """Interfaz estándar NIST FIPS 204 (ML-DSA-65) con soporte nativo liboqs o proveedor KMS/HSM inyectable."""
    def __init__(
        self,
        algorithm: str = "ML-DSA-65",
        sign_fn: Optional[Callable[[bytes], bytes]] = None,
        verify_fn: Optional[Callable[[bytes, bytes, bytes], bool]] = None,
    ):
        self.algorithm = algorithm
        self._sign_fn = sign_fn
        self._verify_fn = verify_fn

    def generate_keypair(self) -> Tuple[str, str]:
        if HAS_LIBOQS:
            with oqs.Signature(self.algorithm) as signer:
                pub = signer.generate_keypair()
                priv = signer.export_secret_key()
                return priv.hex(), pub.hex()
        raise RuntimeError("ML-DSA-65 native backend (liboqs) not installed; pass custom sign_fn/verify_fn for HSM/KMS")

    def sign(self, payload: bytes, priv_hex: str) -> str:
        if self._sign_fn:
            return self._sign_fn(payload).hex()
        if HAS_LIBOQS:
            with oqs.Signature(self.algorithm, bytes.fromhex(priv_hex)) as signer:
                return signer.sign(payload).hex()
        raise RuntimeError("ML-DSA-65 backend unavailable")

    def verify(self, payload: bytes, sig_hex: str, pub_hex: str) -> bool:
        try:
            sig_bytes = bytes.fromhex(sig_hex)
            pub_bytes = bytes.fromhex(pub_hex)
        except ValueError:
            return False
        if self._verify_fn:
            return bool(self._verify_fn(payload, sig_bytes, pub_bytes))
        if HAS_LIBOQS:
            with oqs.Signature(self.algorithm) as verifier:
                return bool(verifier.verify(payload, sig_bytes, pub_bytes))
        return False

def _canonical_pqc_binding_bytes(domain: str, action: str, pq_alg: str, pq_kid: str, body: Optional[str], header_fields: Optional[Dict[str, str]] = None) -> bytes:
    canon_body = canonicalize_text_bytes(body or "").decode("utf-8")
    bound_meta = "|".join(f"{k}={v}" for k, v in sorted((header_fields or {}).items()) if k not in ("sig", "pq_sig"))
    return f"{domain}|{action}|{pq_alg}|{pq_kid}|{bound_meta}\n{canon_body}".encode("utf-8")

def emit_hybrid_pqc_message(
    classical_emitter: SignedAgentEmitter,
    pqc_backend: HybridPqcBackend,
    pqc_priv_hex: str,
    pqc_kid: str,
    domain: str,
    action: str,
    fields: Optional[Dict[str, str]] = None,
    body: Optional[str] = None,
) -> Dict[str, Any]:
    """Emite un mensaje doblemente firmado: Ed25519 (clásico) + ML-DSA-65 (post-cuántico)."""
    from hekt_nova.crypto_signer import sign_header_payload
    probe = classical_emitter.emit_verified(domain, action, {"pq_alg": pqc_backend.algorithm, "pq_kid": pqc_kid, "pq_sig": "00", **(fields or {})}, body=body)
    probe_parsed, _ = parse_hekt_header(probe["message"].splitlines()[0])
    bound_fields = {**probe_parsed.fields}
    binding = _canonical_pqc_binding_bytes(domain, action, pqc_backend.algorithm, pqc_kid, body, bound_fields)
    bound_fields["pq_sig"] = pqc_backend.sign(binding, pqc_priv_hex)
    ordered = [f"{k}={v}" for k, v in bound_fields.items() if k != "sig"]
    uhdr = f"[H::{domain.upper()}] {' | '.join(ordered)} -> emit={action.upper()}"
    new_sig = sign_header_payload(uhdr, classical_emitter.priv_hex)
    full_hdr = f"[H::{domain.upper()}] {' | '.join(ordered)} | sig={new_sig} -> emit={action.upper()}"
    full_msg = f"{full_hdr}\n{body}" if body else full_hdr
    res = {**probe, "header": full_hdr, "message": full_msg, "signature": new_sig}
    if res["status"] == "VALID":
        res["reason"] = "OK_HYBRID_PQC"
    return res

def verify_hybrid_pqc_message(
    message: str,
    trusted_classical_keys: Dict[str, str],
    trusted_pqc_keys: Dict[str, str],
    pqc_backend: HybridPqcBackend,
    expected_audience: Optional[str] = None,
    nonce_store: Optional[object] = None,
    seen_nonces: Optional[Set[str]] = None,
    max_clock_skew: int = 300,
):
    """Verifica fail-closed ambas firmas (Ed25519 AND ML-DSA-65)."""
    lines = message.replace("\r\n", "\n").split("\n", 1)
    parsed, err = parse_hekt_header(lines[0])
    if err or not parsed:
        raise PermissionError(f"INVALID_HEADER:{err}")
    pq_alg = parsed.fields.get("pq_alg")
    pq_kid = parsed.fields.get("pq_kid")
    pq_sig = parsed.fields.get("pq_sig")
    if not pq_alg or not pq_kid or not pq_sig:
        raise PermissionError("MISSING_PQC_HYBRID_FIELDS")
    if pq_alg != pqc_backend.algorithm:
        raise PermissionError("UNSUPPORTED_PQC_ALGORITHM")
    if pq_kid not in trusted_pqc_keys:
        raise PermissionError("UNTRUSTED_PQC_KEY")

    body = lines[1] if len(lines) > 1 else ""
    classical_res = verify_message(
        message,
        canonical_bytes=canonicalize_text_bytes(body) if body else None,
        trusted_keys=trusted_classical_keys,
        expected_audience=expected_audience,
        nonce_store=nonce_store,
        seen_nonces=seen_nonces,
        max_clock_skew=max_clock_skew,
    )
    if classical_res.status != "VALID":
        raise PermissionError(f"CLASSICAL_ED25519_FAILED:{classical_res.reason}")

    binding = _canonical_pqc_binding_bytes(parsed.domains[0], parsed.action, pq_alg, pq_kid, body, parsed.fields)
    if not pqc_backend.verify(binding, pq_sig, trusted_pqc_keys[pq_kid]):
        raise PermissionError("INVALID_PQC_SIGNATURE")
    return classical_res


def is_liboqs_available() -> bool:
    try:
        from dilithium_py.ml_dsa import ML_DSA_65  # type: ignore
        from kyber_py.ml_kem import ML_KEM_768  # type: ignore
        return True
    except Exception:
        return False

def generate_mldsa65_keypair_hex() -> tuple[str, str]:
    """Genera un par de claves NIST FIPS 204 (ML-DSA-65) real (dilithium-py / liboqs)."""
    if os.getenv("HEKT_USE_LIBOQS") == "1":
        import oqs  # type: ignore
        with oqs.Signature("ML-DSA-65") as signer:
            pub = signer.generate_keypair()
            return signer.export_secret_key().hex(), pub.hex()
    from dilithium_py.ml_dsa import ML_DSA_65  # type: ignore
    pub, priv = ML_DSA_65.keygen()
    return priv.hex(), pub.hex()

def create_native_mldsa65_backend(secret_key_hex: Optional[str] = None) -> HybridPqcBackend:
    """Crea un HybridPqcBackend conectado a NIST FIPS 204 ML-DSA-65 real (dilithium-py / liboqs)."""
    sk_bytes = bytes.fromhex(secret_key_hex) if secret_key_hex else None

    def _sign(msg: bytes) -> bytes:
        if sk_bytes is None:
            raise PermissionError("ML_DSA_65_SECRET_KEY_REQUIRED")
        if os.getenv("HEKT_USE_LIBOQS") == "1":
            import oqs  # type: ignore
            with oqs.Signature("ML-DSA-65", secret_key=sk_bytes) as signer:
                return signer.sign(msg)
        from dilithium_py.ml_dsa import ML_DSA_65  # type: ignore
        return ML_DSA_65.sign(sk_bytes, msg)

    def _verify(msg: bytes, sig: bytes, pk: bytes) -> bool:
        if os.getenv("HEKT_USE_LIBOQS") == "1":
            import oqs  # type: ignore
            with oqs.Signature("ML-DSA-65") as verifier:
                return bool(verifier.verify(msg, sig, pk))
        from dilithium_py.ml_dsa import ML_DSA_65  # type: ignore
        return bool(ML_DSA_65.verify(pk, msg, sig))

    return HybridPqcBackend(algorithm="ML-DSA-65", sign_fn=_sign, verify_fn=_verify)
