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
    "CONFLICT": "anomaly",
    "LEDGER_ANOMALY": "anomaly",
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
    if aer1_status in ("not checked", "anomaly"):
        receipt["reason"] = row.get("reason", "MISSING_EXTERNAL_TRACE" if aer1_status == "not checked" else "DUPLICATE_OR_CONFLICTING_RESOLUTION")
    return receipt
