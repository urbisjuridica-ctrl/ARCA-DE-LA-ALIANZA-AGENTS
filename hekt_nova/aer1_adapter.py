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
    "MISMATCH": "verification failed",
    "REJECTED": "rejected with a reason",
    "CONFLICT": "verification failed",
    "LEDGER_ANOMALY": "verification failed",
}

AER1_TO_HEKT_VERDICT = {
    "not checked": "INCONCLUSIVE",
    "verified": "MATCH",
    "verification failed": "MISMATCH", "failed": "MISMATCH",
    "rejected with a reason": "REJECTED", "rejected": "REJECTED",
}

def ledger_row_to_aer1_receipt(row: Dict[str, Any]) -> Dict[str, Any]:
    """Convierte cualquier fila del witness_ledger.jsonl (record_unchecked_claim o reconcile_claim_and_check) en recibo AER-1 draft-26 (schema 0.4)."""
    import json
    from hekt_nova.__version__ import __version__
    verdict = str(row.get('verdict', 'INCONCLUSIVE')).upper()
    aer1_status = HEKT_TO_AER1_STATUS.get(verdict, 'not checked')
    claim_obj = row.get('claim') or {}
    r_fields = claim_obj.get('fields') or {}
    claim_id = row.get('claim_id') or r_fields.get('claim_id')
    task_id = row.get('task_id') or r_fields.get('task_id')
    grant_id = row.get('grant_id') or r_fields.get('grant_id')
    kid = claim_obj.get('kid') or r_fields.get('kid')
    domains = claim_obj.get('domains') or []
    domain = claim_obj.get('domain') or (domains[0] if domains else None)
    action = claim_obj.get('action') or claim_obj.get('emit')
    claim_hash = row.get('header_sha256') or row.get('claim_sha256') or row.get('claim_hash')
    check_hash = row.get('trace_sha256') or row.get('check_sha256') or row.get('check_hash')
    prev_h = row.get('prev_row_hash') or row.get('prev_hash')
    rec_h = row.get('row_hash') or row.get('record_hash')
    has_check = bool(check_hash) or verdict in ('MATCH', 'MISMATCH', 'CONFLICT', 'LEDGER_ANOMALY')
    prov = 'EXECUTED BY HEKT-NOVA' if has_check else 'LOGGED BY AGENT'
    in_h = f'sha256:{claim_hash}' if claim_hash and not str(claim_hash).startswith('sha256:') else claim_hash
    chk_h = f'sha256:{check_hash}' if check_hash and not str(check_hash).startswith('sha256:') else check_hash
    payload = {
        'claim_id': claim_id,
        'input_hash': in_h,
        'issuer_claims': {
            'domain': domain,
            'action': action,
            'kid': kid,
            'task_id': task_id,
            'grant_id': grant_id,
        },
        'verdict': verdict,
        'check_hash': chk_h,
        'prev_hash': prev_h,
        'row_hash': rec_h,
    }
    raw_b = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    diag = row.get('reason') if (aer1_status == 'not checked' or verdict in ('CONFLICT', 'LEDGER_ANOMALY')) else None
    rec = to_aer1_draft26_receipt(
        raw_b, tool_name='hekt-nova', tool_version=__version__, tool_scope='deterministic-audit',
        provenance_class=prov, verification_status=aer1_status, conflict_diagnostic=diag,
    )
    rec['spec'] = 'AER-1'
    rec['claim_id'] = claim_id
    rec['canonical_claim_hash'] = claim_hash
    rec['prev_receipt_hash'] = prev_h
    rec['receipt_hash'] = rec_h
    rec['timestamp_utc'] = row.get('timestamp_utc') or row.get('timestamp') or rec['created_at']
    if row.get('retry_of_claim_id'):
        rec['retry_of_claim_id'] = row['retry_of_claim_id']
    if task_id:
        rec['task_id'] = task_id
    if grant_id:
        rec['grant_id'] = grant_id
    if aer1_status == 'not checked' or verdict in ('CONFLICT', 'LEDGER_ANOMALY'):
        rec['reason'] = row.get('reason', 'MISSING_EXTERNAL_TRACE' if aer1_status == 'not checked' else 'DUPLICATE_OR_CONFLICTING_RESOLUTION')
    return rec

def to_aer1_draft26_receipt(
    raw_output_bytes: bytes,
    tool_name: str = "hekt_nova_verifier",
    tool_version: str = "3.4.2",
    tool_scope: str = "deterministic-audit",
    provenance_class: str = "LOGGED BY AGENT",
    verification_status: str = "not checked",
    conflict_diagnostic: str | None = None,
    anchors: list | None = None,
    receipt_url: str | None = None,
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
    if anchors is not None:
        if not isinstance(anchors, list) or not anchors or not all(
            isinstance(a, dict) and isinstance(a.get("type"), str) and a["type"].strip()
            and isinstance(a.get("digest"), str) and a["digest"].startswith("sha256:") and len(a["digest"]) == 71
            for a in anchors
        ):
            raise ValueError("INVALID_ANCHORS_FORMAT")
        rec["anchors"] = [dict(a) for a in anchors]
    if receipt_url is not None:
        if not isinstance(receipt_url, str) or not receipt_url.startswith("https://"):
            raise ValueError("INVALID_RECEIPT_URL")
        rec["receipt_url"] = receipt_url
    return rec

AER1_SECTION6_OUTCOMES = {"verified", "verification failed", "rejected with a reason", "not checked", "absent"}

def verify_aer1_draft26_receipt(
    receipt: Dict[str, Any],
    *,
    expected_id: str | None = None,
    expected_receipt_url: str | None = None,
    trusted_anchor_digests: set | None = None,
) -> Dict[str, Any]:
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
    if expected_id and rid != expected_id:
        return _fail("EXPECTED_ID_MISMATCH")
    r_url = receipt.get("receipt_url")
    if r_url is not None and (not isinstance(r_url, str) or not r_url.startswith("https://")):
        return _fail("INVALID_RECEIPT_URL")
    if expected_receipt_url and r_url != expected_receipt_url:
        return _fail("EXPECTED_RECEIPT_URL_MISMATCH")
    anchors_status = "absent"
    raw_anchors = receipt.get("anchors")
    if raw_anchors is not None:
        if not isinstance(raw_anchors, list) or not raw_anchors or not all(
            isinstance(a, dict) and isinstance(a.get("type"), str) and a["type"].strip()
            and isinstance(a.get("digest"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", a["digest"])
            for a in raw_anchors
        ):
            return _fail("INVALID_ANCHOR_FORMAT")
        anchors_status = "present"
        if trusted_anchor_digests and any(a["digest"] in trusted_anchor_digests for a in raw_anchors):
            anchors_status = "verified"
    id_ok = (expected_id and rid == expected_id) or (expected_receipt_url and r_url == expected_receipt_url)
    return {"structural_verdict": "pass", "reason": "AER1_DRAFT26_SECTION6_PASS", "decoded_byte_length": len(raw), "metadata_byte_length": len(meta), "output_hash": out_h, "metadata_hash": meta_h, "producer_verification_status": receipt["verification_status"], "id_verdict": "verified" if id_ok else "unverified", "anchors": anchors_status, "authorship_or_completion_established": False}
