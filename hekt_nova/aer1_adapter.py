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

AER1_SECTION6_OUTCOMES = {"verified", "verification failed", "rejected with a reason", "not checked", "absent"}

def verify_aer1_draft26_receipt(receipt: Dict[str, Any], *, expected_id: str | None = None) -> Dict[str, Any]:
    import base64, hashlib, json, re
    from datetime import datetime
    def _fail(reason: str) -> Dict[str, Any]:
        return {"structural_verdict": "fail", "reason": reason, "id_verdict": "unverified", "anchors": "absent", "authorship_or_completion_established": False}
    if not isinstance(receipt, dict):
        return _fail("INVALID_RECEIPT_TYPE")
    req = {"id", "receipt_schema_version", "created_at", "tool", "provenance_class", "canonical_bytes", "output_hash", "verification_status", "metadata_hash"}
    if req - set(receipt.keys()):
        return _fail("MISSING_TABLE1_FIELDS")
    if receipt.get("receipt_schema_version") != "0.4":
        return _fail("UNSUPPORTED_SCHEMA_VERSION")
    rid = receipt.get("id")
    if not isinstance(rid, str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", rid):
        return _fail("INVALID_UUID_V4")
    cat = receipt.get("created_at")
    if not isinstance(cat, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", cat):
        return _fail("INVALID_CREATED_AT_FORMAT")
    try:
        datetime.strptime(cat, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return _fail("INVALID_CALENDAR_TIMESTAMP")
    tool = receipt.get("tool")
    if not isinstance(tool, dict) or set(tool.keys()) != {"name", "scope", "version"} or not all(isinstance(tool[k], str) and tool[k].strip() for k in ("name", "scope", "version")):
        return _fail("INVALID_TOOL_OBJECT")
    prov = receipt.get("provenance_class")
    if not isinstance(prov, str) or not (prov in {"LOGGED BY AGENT", "ASSERTED BY USER"} or re.fullmatch(r"EXECUTED BY [A-Z0-9 _.-]+", prov)):
        return _fail("INVALID_PROVENANCE_CLASS")
    if receipt.get("verification_status") not in AER1_SECTION6_OUTCOMES:
        return _fail("INVALID_VERIFICATION_STATUS")
    b64 = receipt.get("canonical_bytes")
    if not isinstance(b64, str) or not b64:
        return _fail("INVALID_CANONICAL_BYTES_TYPE")
    try:
        raw = base64.b64decode(b64.encode("ascii"), validate=True)
    except Exception:
        return _fail("INVALID_BASE64_ENCODING")
    if base64.b64encode(raw).decode("ascii") != b64:
        return _fail("NON_CANONICAL_BASE64_SPELLING")
    out_h = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    if receipt.get("output_hash") != out_h:
        return _fail("OUTPUT_HASH_MISMATCH")
    meta = json.dumps({"created_at": cat, "id": rid, "output_hash": out_h, "provenance_class": prov, "receipt_schema_version": "0.4", "tool": tool}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    meta_h = f"sha256:{hashlib.sha256(meta).hexdigest()}"
    if receipt.get("metadata_hash") != meta_h:
        return _fail("METADATA_HASH_MISMATCH")
    return {"structural_verdict": "pass", "reason": "AER1_DRAFT26_SECTION6_PASS", "decoded_byte_length": len(raw), "metadata_byte_length": len(meta), "output_hash": out_h, "metadata_hash": meta_h, "producer_verification_status": receipt["verification_status"], "id_verdict": "verified" if (expected_id and rid == expected_id) else "unverified", "anchors": "absent", "authorship_or_completion_established": False}
