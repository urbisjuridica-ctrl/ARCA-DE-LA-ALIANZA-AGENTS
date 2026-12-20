from hekt_nova.reconciler_audit import _locked_append_line, _locked_append_chained, _locked_append_chained
"""
Pipeline E2E Soberano de HEKT-NOVA v3.0.4:
Une en un único flujo auditable:
  1. Cadena de delegación multi-salto con control anti-escalada de scope (delegation_chain.py)
  2. Cifrado híbrido post-cuántico X25519 + ML-KEM-768 + ChaCha20-Poly1305 anclado al Códice (pqc_cipher.py)
  3. Registro append-only NOT_CHECKED -> MATCH (reconciler_audit.py)
  4. Traducción bidireccional de recibos al estándar AER-1 (aer1_adapter.py)
"""
import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.delegation_chain import verify_delegation_chain
from hekt_nova.pqc_cipher import (
    DEFAULT_CODEX_PATH,
    HybridKemBackend,
    decrypt_with_codex,
    encrypt_with_codex,
)
from hekt_nova.pqc_hybrid import HybridPqcBackend
from hekt_nova.reconciler_audit import record_unchecked_claim

def _append_resolution_row(
    ledger_path: str,
    claim_id: str,
    verdict: str,
    claim_sha256: str,
    check_sha256: str,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    prev_hash = "0" * 64
    prior_resolutions = []
    with open(ledger_path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
        if lines:
            prev_hash = json.loads(lines[-1]).get("row_hash", prev_hash)
            for ln in lines:
                rec = json.loads(ln)
                if rec.get("claim_id") == claim_id and rec.get("verdict") in ("MATCH", "MISMATCH"):
                    prior_resolutions.append(rec)

    if prior_resolutions:
        verdict = "CONFLICT"
        reason = "DUPLICATE_OR_CONFLICTING_RESOLUTION"

    row: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "claim_id": claim_id,
        "verdict": verdict,
        "claim_sha256": claim_sha256,
        "check_sha256": check_sha256,
        "prev_hash": prev_hash,
    }
    if reason:
        row["reason"] = reason
    row["row_hash"] = hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    row["record_hash"] = row["row_hash"]
    _locked_append_line(ledger_path, json.dumps(row, sort_keys=True) + "\n")
    return row

def seal_delegated_codex_envelope(
    delegation_chain: Sequence[str],
    secret_payload: str,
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
) -> Dict[str, Any]:
    """Empaqueta una cadena de delegación multi-salto junto a un sobre cifrado post-cuántico anclado al Códice."""
    if not delegation_chain:
        raise ValueError("delegation_chain cannot be empty")
    chain_digest = hashlib.sha256("\n".join(delegation_chain).encode("utf-8")).hexdigest()
    sealed = encrypt_with_codex(
        plaintext=secret_payload,
        codex_entry_file=codex_entry_file,
        recipient_x25519_pub_hex=recipient_x25519_pub_hex,
        recipient_kem_pub_hex=recipient_kem_pub_hex,
        classical_emitter=classical_emitter,
        pqc_sig_backend=pqc_sig_backend,
        pqc_sig_priv_hex=pqc_sig_priv_hex,
        pqc_sig_kid=pqc_sig_kid,
        kem_backend=kem_backend,
        codex_manifest_path=codex_manifest_path,
        private_codex_path=private_codex_path,
        extra_fields={"chain_sha256": chain_digest, "chain_hops": str(len(delegation_chain))},
    )
    return {
        "protocol": "HEKT-NOVA-E2E-VAULT-v3.0.4",
        "delegation_chain": list(delegation_chain),
        "chain_sha256": chain_digest,
        "sealed_message": sealed["message"],
    }

def process_delegated_codex_envelope(
    envelope: Dict[str, Any],
    claim_id: str,
    ledger_path: str,
    trusted_classical_keys: Dict[str, str],
    trusted_pqc_sig_keys: Dict[str, str],
    pqc_sig_backend: HybridPqcBackend,
    kem_backend: HybridKemBackend,
    recipient_x25519_priv_hex: str,
    recipient_kem_priv_hex: str,
    expected_chain_audiences: Optional[Sequence[Optional[str]]] = None,
    expected_vault_audience: Optional[str] = None,
    codex_manifest_path: str = DEFAULT_CODEX_PATH,
    private_codex_path: Optional[str] = None,
    seen_nonces: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta el ciclo fail-closed completo en el nodo receptor:
      1. Registra ingreso explícito NOT_CHECKED ('not checked' en AER-1) en el ledger append-only.
      2. Verifica la cadena multi-salto y su enlace SHA-256 al sobre cifrado.
      3. Verifica firmas Ed25519 + ML-DSA-65, anclaje al Códice y descifra ChaCha20-Poly1305.
      4. Añade fila terminal MATCH (o MISMATCH si falla) sin mutar la fila NOT_CHECKED y devuelve recibos AER-1.
    """
    nonces = seen_nonces if seen_nonces is not None else set()
    sealed_message = envelope["sealed_message"]
    chain = envelope["delegation_chain"]
    claim_sha256 = hashlib.sha256(sealed_message.encode("utf-8")).hexdigest()

    # Fase 1: Estado explícito de ingreso antes de verificar (AER-1 "not checked")
    ingress_row = record_unchecked_claim(
        claim_header=sealed_message.splitlines()[0],
        claim_id=claim_id,
        ledger_path=ledger_path,
    )
    aer1_receipts: List[Dict[str, Any]] = [ledger_row_to_aer1_receipt(ingress_row)]

    try:
        # Fase 2: Verificación de cadena de delegación multi-salto y enlace criptográfico
        chain_ver = verify_delegation_chain(
            chain,
            trusted_keys=trusted_classical_keys,
            expected_audiences=expected_chain_audiences,
            seen_nonces=nonces,
        )
        recomputed_chain_sha = hashlib.sha256("\n".join(chain).encode("utf-8")).hexdigest()
        if recomputed_chain_sha != envelope.get("chain_sha256") or f"chain_sha256={recomputed_chain_sha}" not in sealed_message.splitlines()[0]:
            raise PermissionError("ENVELOPE_CHAIN_BINDING_MISMATCH")

        # Fase 3: Verificación híbrida post-cuántica + Códice + descifrado AEAD
        decrypted = decrypt_with_codex(
            sealed_message=sealed_message,
            recipient_x25519_priv_hex=recipient_x25519_priv_hex,
            recipient_kem_priv_hex=recipient_kem_priv_hex,
            trusted_classical_keys=trusted_classical_keys,
            trusted_pqc_sig_keys=trusted_pqc_sig_keys,
            pqc_sig_backend=pqc_sig_backend,
            kem_backend=kem_backend,
            codex_manifest_path=codex_manifest_path,
            private_codex_path=private_codex_path,
            expected_audience=expected_vault_audience,
            seen_nonces=nonces,
        )
        check_sha256 = hashlib.sha256(decrypted["plaintext"].encode("utf-8")).hexdigest()

        # Fase 4: Resolución append-only MATCH (AER-1 "verified")
        match_row = _append_resolution_row(
            ledger_path=ledger_path,
            claim_id=claim_id,
            verdict="MATCH",
            claim_sha256=claim_sha256,
            check_sha256=check_sha256,
        )
        aer1_receipts.append(ledger_row_to_aer1_receipt(match_row))
        return {
            "status": "VALID",
            "claim_id": claim_id,
            "delegation_hops": chain_ver["hops"],
            "effective_scope": chain_ver["effective_scope"],
            "codex_entry": decrypted["codex_entry"],
            "plaintext": decrypted["plaintext"],
            "aer1_lifecycle": aer1_receipts,
        }
    except Exception as exc:
        mismatch_row = _append_resolution_row(
            ledger_path=ledger_path,
            claim_id=claim_id,
            verdict="MISMATCH",
            claim_sha256=claim_sha256,
            check_sha256="0" * 64,
            reason=str(exc),
        )
        aer1_receipts.append(ledger_row_to_aer1_receipt(mismatch_row))
        raise PermissionError(f"E2E_VAULT_VERIFICATION_FAILED:{exc}")
