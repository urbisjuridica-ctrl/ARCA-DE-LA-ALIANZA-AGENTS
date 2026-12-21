"""
Adaptador ejecutable de interoperabilidad a nivel de estados entre HEKT-NOVA v3.0.5 y AER-1.
Traduce entradas de witness_ledger.jsonl (INCONCLUSIVE / MATCH / MISMATCH) a recibos AER-1
sin redondear jamás un claim sin verificar ('not checked') a verificado.
"""
from typing import Any, Dict

HEKT_TO_AER1_STATUS = {
    "INCONCLUSIVE": "not checked",
    "NOT_CHECKED": "not checked",
    "MATCH": "verified",
    "MISMATCH": "failed",
    "REJECTED": "rejected",
    "CONFLICT": "verification failed",
    "LEDGER_ANOMALY": "verification failed",
}

AER1_TO_HEKT_VERDICT = {
    "not checked": "INCONCLUSIVE",
    "verified": "MATCH",
    "failed": "MISMATCH",
    "rejected": "REJECTED",
}

def ledger_row_to_aer1_receipt(row: Dict[str, Any]) -> Dict[str, Any]:
    """Convierte una fila del witness_ledger.jsonl de HEKT-NOVA al formato de recibo AER-1."""
    verdict = str(row.get("verdict", "INCONCLUSIVE")).upper()
    aer1_status = HEKT_TO_AER1_STATUS.get(verdict, "not checked")
    receipt: Dict[str, Any] = {
        "spec": "AER-1",
        "claim_id": row.get("claim_id"),
        "verification_status": aer1_status,
        "canonical_claim_hash": row.get("header_sha256") or row.get("claim_sha256"),
        "output_hash": row.get("trace_sha256") or row.get("check_sha256"),
        "prev_receipt_hash": row.get("prev_row_hash") or row.get("prev_hash"),
        "receipt_hash": row.get("row_hash"),
        "timestamp_utc": row.get("timestamp_utc"),
    }
    if row.get("retry_of_claim_id"):
        receipt["retry_of_claim_id"] = row["retry_of_claim_id"]
    if aer1_status == "not checked" or verdict in ("CONFLICT", "LEDGER_ANOMALY"):
        receipt["reason"] = row.get("reason", "MISSING_EXTERNAL_TRACE" if aer1_status == "not checked" else "DUPLICATE_OR_CONFLICTING_RESOLUTION")
    return receipt

def to_aer1_draft26_receipt(
    raw_output_bytes: bytes,
    tool_name: str = "hekt_nova_verifier",
    tool_version: str = "3.0.7",
    tool_scope: str = "deterministic-audit",
    provenance_class: str = "LOGGED BY AGENT",
    verification_status: str = "not checked",
    conflict_diagnostic: str | None = None,
) -> dict:
    import base64, hashlib, json, uuid
    from datetime import datetime, timezone

    rid = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    b64 = base64.b64encode(raw_output_bytes).decode("ascii")
    out_hash = f"sha256:{hashlib.sha256(raw_output_bytes).hexdigest()}"
    tool_obj = {"name": tool_name, "scope": tool_scope, "version": tool_version}
    meta_block = {
        "created_at": created_at,
        "id": rid,
        "output_hash": out_hash,
        "provenance_class": provenance_class,
        "receipt_schema_version": "0.4",
        "tool": tool_obj,
    }
    meta_hash = f"sha256:{hashlib.sha256(json.dumps(meta_block, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()}"
    rec = {
        "id": rid,
        "receipt_schema_version": "0.4",
        "created_at": created_at,
        "tool": tool_obj,
        "provenance_class": provenance_class,
        "canonical_bytes": b64,
        "output_hash": out_hash,
        "verification_status": verification_status,
        "metadata_hash": meta_hash,
    }
    if conflict_diagnostic:
        rec["diagnostic"] = conflict_diagnostic
    return rec
