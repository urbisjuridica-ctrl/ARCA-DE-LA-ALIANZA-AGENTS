import hashlib
import json
import os
from typing import Any, Callable, Dict, Optional, Set, Tuple
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from hekt_nova.hekt_external_verifier import parse_hekt_header
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.pqc_hybrid import HybridPqcBackend, emit_hybrid_pqc_message, verify_hybrid_pqc_message

DEFAULT_CODEX_PATH = "builtin://hekt-nova-pqc-domain-sep-v1"

class CodexCipherError(PermissionError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"HEKT Codex PQC cipher fail-closed: {reason}")

class HybridKemBackend:
    """Interfaz estándar NIST FIPS 203 (ML-KEM-768) con soporte liboqs o proveedor KMS/HSM inyectable."""
    def __init__(
        self,
        algorithm: str = "ML-KEM-768",
        encapsulate_fn: Optional[Callable[[bytes], Tuple[bytes, bytes]]] = None,
        decapsulate_fn: Optional[Callable[[bytes, bytes], bytes]] = None,
    ):
        self.algorithm = algorithm
        self._encapsulate_fn = encapsulate_fn
        self._decapsulate_fn = decapsulate_fn

    def encapsulate(self, recipient_kem_pub_hex: str) -> Tuple[str, bytes]:
        pk = bytes.fromhex(recipient_kem_pub_hex)
        if self._encapsulate_fn is not None:
            ct, ss = self._encapsulate_fn(pk)
            return ct.hex(), ss
        try:
            if os.getenv("HEKT_USE_LIBOQS") == "1":
                import oqs  # type: ignore
                with oqs.KeyEncapsulation(self.algorithm) as kem:
                    ct, ss = kem.encap_secret(pk)
                    return ct.hex(), ss
            from kyber_py.ml_kem import ML_KEM_768  # type: ignore
            ss, ct = ML_KEM_768.encaps(pk)
            return ct.hex(), ss
        except Exception as exc:
            raise CodexCipherError(f"ML_KEM_BACKEND_UNAVAILABLE:{exc}")

    def decapsulate(self, ciphertext_hex: str, recipient_kem_priv_hex: str) -> bytes:
        ct = bytes.fromhex(ciphertext_hex)
        sk = bytes.fromhex(recipient_kem_priv_hex)
        if self._decapsulate_fn is not None:
            return self._decapsulate_fn(ct, sk)
        try:
            if os.getenv("HEKT_USE_LIBOQS") == "1":
                import oqs  # type: ignore
                with oqs.KeyEncapsulation(self.algorithm, secret_key=sk) as kem:
                    return kem.decap_secret(ct)
            from kyber_py.ml_kem import ML_KEM_768  # type: ignore
            return ML_KEM_768.decaps(sk, ct)
        except Exception as exc:
            raise CodexCipherError(f"ML_KEM_BACKEND_UNAVAILABLE:{exc}")

def generate_x25519_keypair_hex() -> Tuple[str, str]:
    priv = X25519PrivateKey.generate()
    pub = priv.public_key()
    priv_hex = priv.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    ).hex()
    pub_hex = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    return priv_hex, pub_hex

def load_and_verify_codex_entry(
    codex_entry_file: str,
    codex_manifest_path: str = DEFAULT_CODEX_PATH,
    private_codex_path: Optional[str] = None,
) -> Tuple[str, str]:
    """Deriva el anclaje de dominio determinista (o verifica un manifiesto explícito en disco si se proporciona)."""
    if codex_manifest_path == DEFAULT_CODEX_PATH and not os.path.exists(codex_manifest_path):
        domain_root = hashlib.sha256(b"HEKT-NOVA-PQC-DOMAIN-SEP-v1").hexdigest()
        entry_sha = hashlib.sha256(f"HEKT-NOVA-ENTRY:{codex_entry_file}".encode("utf-8")).hexdigest()
        if private_codex_path:
            if not os.path.exists(private_codex_path):
                raise CodexCipherError("PRIVATE_CODEX_NOT_FOUND")
            priv_digest = hashlib.sha256(open(private_codex_path, "rb").read()).hexdigest()
            entry_sha = hashlib.sha256(f"{entry_sha}:{priv_digest}".encode("utf-8")).hexdigest()
        return entry_sha, domain_root
    if not os.path.exists(codex_manifest_path):
        raise CodexCipherError("CODEX_MANIFEST_NOT_FOUND")
    manifest = json.loads(open(codex_manifest_path, encoding="utf-8").read())
    entries = manifest.get("entries", [])
    recomputed_root = hashlib.sha256(
        json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if recomputed_root != manifest.get("codex_root_sha256"):
        raise CodexCipherError("CODEX_ROOT_HASH_TAMPERED")

    match = next((e for e in entries if e.get("file") == codex_entry_file), None)
    if not match:
        raise CodexCipherError("CODEX_ENTRY_NOT_FOUND")

    entry_sha = match["sha256"]
    if private_codex_path:
        if not os.path.exists(private_codex_path):
            raise CodexCipherError("PRIVATE_CODEX_NOT_FOUND")
        priv_digest = hashlib.sha256(open(private_codex_path, "rb").read()).hexdigest()
        entry_sha = hashlib.sha256(f"{entry_sha}:{priv_digest}".encode("utf-8")).hexdigest()

    return entry_sha, recomputed_root

def _derive_session_key(
    ss_x25519: bytes,
    ss_mlkem: bytes,
    entry_sha256_hex: str,
    codex_root_hex: str,
    context_info: bytes,
) -> bytes:
    ikm = ss_x25519 + ss_mlkem + bytes.fromhex(entry_sha256_hex)
    salt = bytes.fromhex(codex_root_hex)
    return HKDF(
        algorithm=hashes.SHA3_512(),
        length=32,
        salt=salt,
        info=b"HEKT-NOVA-v3.0.4-ARCA-CODEX-PQ-AEAD:" + context_info,
    ).derive(ikm)

def encrypt_with_codex(
    plaintext: str,
    codex_entry_file: str,
    recipient_x25519_pub_hex: str,
    recipient_kem_pub_hex: str,
    classical_emitter: SignedAgentEmitter,
    pqc_sig_backend: HybridPqcBackend,
    pqc_sig_priv_hex: str,
    pqc_sig_kid: str,
    kem_backend: HybridKemBackend,
    codex_manifest_path: str = DEFAULT_CODEX_PATH,
    private_codex_path: Optional[str] = None,
    domain: str = "AUD",
    action: str = "ATTEST_ARTIFACT",
    extra_fields: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Cifra un payload con X25519 + ML-KEM-768 + ChaCha20-Poly1305 anclado al Códice del Arca y firma híbrida."""
    entry_sha, codex_root = load_and_verify_codex_entry(
        codex_entry_file, codex_manifest_path=codex_manifest_path, private_codex_path=private_codex_path
    )

    eph_priv = X25519PrivateKey.generate()
    eph_pub_hex = eph_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    ss_x25519 = eph_priv.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(recipient_x25519_pub_hex)))
    kem_ct_hex, ss_mlkem = kem_backend.encapsulate(recipient_kem_pub_hex)

    aead_nonce = os.urandom(12)
    session_key = _derive_session_key(
        ss_x25519, ss_mlkem, entry_sha, codex_root, f"{codex_entry_file}:{eph_pub_hex}".encode("utf-8")
    )

    # Primero ciframos el texto y luego vinculamos el ciphertext hex al body firmado (SHA-256 + Ed25519 + ML-DSA-65)
    aad_context = f"{codex_entry_file}|{codex_root}|{eph_pub_hex}|{kem_ct_hex}".encode("utf-8")
    ciphertext = ChaCha20Poly1305(session_key).encrypt(aead_nonce, plaintext.encode("utf-8"), aad_context)
    sealed_payload = f"{aead_nonce.hex()}:{ciphertext.hex()}"

    fields = {
        "enc": f"X25519_{kem_backend.algorithm}_ChaCha20Poly1305",
        "codex_entry": codex_entry_file,
        "codex_root": codex_root[:16],
        "eph_pk": eph_pub_hex,
        "kem_ct": kem_ct_hex,
        **(extra_fields or {}),
    }
    signed = emit_hybrid_pqc_message(
        classical_emitter,
        pqc_sig_backend,
        pqc_sig_priv_hex,
        pqc_sig_kid,
        domain,
        action,
        fields=fields,
        body=sealed_payload,
    )
    if signed["status"] != "VALID":
        raise CodexCipherError(signed["reason"])
    return signed

def decrypt_with_codex(
    sealed_message: str,
    recipient_x25519_priv_hex: str,
    recipient_kem_priv_hex: str,
    trusted_classical_keys: Dict[str, str],
    trusted_pqc_sig_keys: Dict[str, str],
    pqc_sig_backend: HybridPqcBackend,
    kem_backend: HybridKemBackend,
    codex_manifest_path: str = DEFAULT_CODEX_PATH,
    private_codex_path: Optional[str] = None,
    expected_audience: Optional[str] = None,
    seen_nonces: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Verifica firma híbrida (Ed25519 + ML-DSA-65), valida anclaje al Códice y descifra ChaCha20-Poly1305 fail-closed."""
    try:
        ver = verify_hybrid_pqc_message(
            sealed_message,
            trusted_classical_keys=trusted_classical_keys,
            trusted_pqc_keys=trusted_pqc_sig_keys,
            pqc_backend=pqc_sig_backend,
            expected_audience=expected_audience,
            seen_nonces=seen_nonces,
        )
    except PermissionError as exc:
        raise CodexCipherError(str(exc))
    if ver.status != "VALID":
        raise CodexCipherError(ver.reason)

    lines = sealed_message.replace("\r\n", "\n").split("\n", 1)
    if len(lines) != 2:
        raise CodexCipherError("MALFORMED_CIPHERTEXT_BODY")
    header_line, body_line = lines
    if ":" not in body_line:
        raise CodexCipherError("MALFORMED_CIPHERTEXT_BODY")
    parsed, err = parse_hekt_header(header_line)
    if err or not parsed:
        raise CodexCipherError(f"INVALID_HEADER:{err}")

    codex_entry_file = parsed.fields.get("codex_entry", "")
    eph_pub_hex = parsed.fields.get("eph_pk", "")
    kem_ct_hex = parsed.fields.get("kem_ct", "")
    entry_sha, codex_root = load_and_verify_codex_entry(
        codex_entry_file, codex_manifest_path=codex_manifest_path, private_codex_path=private_codex_path
    )
    if parsed.fields.get("codex_root") != codex_root[:16]:
        raise CodexCipherError("CODEX_ROOT_PREFIX_MISMATCH")

    rec_priv = X25519PrivateKey.from_private_bytes(bytes.fromhex(recipient_x25519_priv_hex))
    ss_x25519 = rec_priv.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(eph_pub_hex)))
    ss_mlkem = kem_backend.decapsulate(kem_ct_hex, recipient_kem_priv_hex)

    session_key = _derive_session_key(
        ss_x25519, ss_mlkem, entry_sha, codex_root, f"{codex_entry_file}:{eph_pub_hex}".encode("utf-8")
    )
    nonce_hex, ct_hex = body_line.split(":", 1)
    aad_context = f"{codex_entry_file}|{codex_root}|{eph_pub_hex}|{kem_ct_hex}".encode("utf-8")
    try:
        pt_bytes = ChaCha20Poly1305(session_key).decrypt(bytes.fromhex(nonce_hex), bytes.fromhex(ct_hex), aad_context)
    except Exception:
        raise CodexCipherError("AEAD_DECRYPTION_OR_CODEX_BINDING_FAILED")

    return {
        "status": "VALID",
        "codex_entry": codex_entry_file,
        "codex_root": codex_root,
        "plaintext": pt_bytes.decode("utf-8"),
    }


def generate_mlkem768_keypair_hex() -> Tuple[str, str]:
    """Genera un par de claves NIST FIPS 203 (ML-KEM-768) real (kyber-py / liboqs)."""
    try:
        if os.getenv("HEKT_USE_LIBOQS") == "1":
            import oqs  # type: ignore
            with oqs.KeyEncapsulation("ML-KEM-768") as kem:
                pub = kem.generate_keypair()
                return kem.export_secret_key().hex(), pub.hex()
        from kyber_py.ml_kem import ML_KEM_768  # type: ignore
        pub, priv = ML_KEM_768.keygen()
        return priv.hex(), pub.hex()
    except Exception as exc:
        raise CodexCipherError(f"ML_KEM_KEYGEN_UNAVAILABLE:{exc}")
