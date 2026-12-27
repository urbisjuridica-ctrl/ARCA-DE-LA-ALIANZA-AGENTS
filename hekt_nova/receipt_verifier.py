from __future__ import annotations

import base64, hashlib, json, re, tempfile, time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Union
from hekt_nova.aer1_adapter import verify_aer1_draft26_receipt
from hekt_nova.crypto_signer import verify_header_signature
from hekt_nova.nonce_store import SqliteNonceStore

_SIG_RE = re.compile(r"\s*\|\s*sig=([0-9a-fA-F]{128})\b")
_SHA_RE = re.compile(r"\bsha256=([0-9a-fA-F]{64})\b")
_AER1_FULL_RE = re.compile(r"\baer1_receipt_sha256=(?:sha256:)?([0-9a-fA-F]{64})\b")
_AUD_RE = re.compile(r"\baud=([^\s|]+)")
_TS_RE = re.compile(r"\bts=(\d+)")
_NONCE_RE = re.compile(r"\bnonce=([^\s|]+)")
_EMIT_RE = re.compile(r"->\s*emit=([A-Z0-9_]+)\s*$")
_PROD_HDR_SHA_RE = re.compile(r"\bproducer_header_sha256=(?:sha256:)?([0-9a-fA-F]{64})\b")
_TASK_ID_RE = re.compile(r"\btask_id=([^\s|]+)")
_APPROVED_ACT_RE = re.compile(r"\bapproved_action=([A-Z0-9_]+)\b")

def compute_aer1_receipt_sha256(receipt: Dict[str, Any]) -> str:
    canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

def extract_ed25519_signing_preimage(header_line: str) -> bytes:
    clean = header_line.strip().splitlines()[0].strip()
    return _SIG_RE.sub("", clean).encode("utf-8")

def _normalize_trusted_keys(keys: Optional[Union[Dict[str, str], Iterable[str]]]) -> set[str]:
    if keys is None:
        return set()
    vals = keys.values() if isinstance(keys, dict) else keys
    return {k.strip().lower() for k in vals if isinstance(k, str) and k.strip()}

def _verify_single_envelope(msg: str, pub_hex: str, expected_aud: Optional[str], max_age: Optional[int], store: Optional[SqliteNonceStore], role: str) -> Dict[str, Any]:
    if not isinstance(msg, str) or not msg.strip():
        return {"ok": False, "reason": f"EMPTY_{role}_MESSAGE"}
    parts = msg.replace("\r\n", "\n").split("\n", 1)
    hdr, body = parts[0].strip(), (parts[1] if len(parts) > 1 else "")
    sm = _SIG_RE.search(hdr)
    if not sm:
        return {"ok": False, "reason": f"{role}_MISSING_ED25519_SIG"}
    unsigned_hdr = extract_ed25519_signing_preimage(hdr).decode("utf-8")
    if not verify_header_signature(unsigned_hdr, sm.group(1).lower(), pub_hex):
        return {"ok": False, "reason": f"{role}_ED25519_SIGNATURE_INVALID"}
    sham = _SHA_RE.search(hdr)
    if not sham:
        return {"ok": False, "reason": f"{role}_MISSING_PAYLOAD_SHA256"}
    actual_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if sham.group(1).lower() != actual_sha:
        return {"ok": False, "reason": f"{role}_PAYLOAD_SHA256_MISMATCH"}
    if expected_aud is not None:
        am = _AUD_RE.search(hdr)
        if not am or am.group(1) != expected_aud:
            return {"ok": False, "reason": f"{role}_AUDIENCE_MISMATCH"}
    if max_age is not None:
        tm = _TS_RE.search(hdr)
        if not tm or abs(int(time.time()) - int(tm.group(1))) > max_age:
            return {"ok": False, "reason": f"{role}_TIMESTAMP_EXPIRED_OR_FUTURE"}
    nonce_key = None
    if store is not None:
        if max_age is not None and getattr(store, "retention_seconds", 0) < max(900, 2 * max_age):
            return {"ok": False, "reason": "INSUFFICIENT_NONCE_RETENTION"}
        nm = _NONCE_RE.search(hdr)
        if not nm:
            return {"ok": False, "reason": f"{role}_MISSING_NONCE"}
        nonce_key = f"{pub_hex.lower()}:{nm.group(1)}"
        if getattr(store, "_commit_deferred", False):
            pass
        elif not store.add_if_absent(nonce_key):
            return {"ok": False, "reason": "NONCE_REPLAY_DETECTED"}
    return {"ok": True, "hdr": hdr, "unsigned_hdr": unsigned_hdr, "body": body, "actual_sha": actual_sha, "nonce_key": nonce_key}

def verify_dual_signed_hekt_and_aer1(
    producer_claim_message: str,
    producer_pub_key_hex: str,
    verifier_check_message: str,
    verifier_pub_key_hex: str,
    aer1_receipt: Dict[str, Any],
    *,
    trusted_verifier_keys: Optional[Union[Dict[str, str], Iterable[str]]] = None,
    expected_audience: Optional[str] = None,
    max_age_seconds: Optional[int] = None,
    nonce_store: Optional[SqliteNonceStore] = None,
    allowed_producer_header_keys: Optional[Iterable[str]] = None,
    enforce_producer_header_allowlist: bool = True,
    allow_stateless_historical_audit: bool = False,
) -> Dict[str, Any]:
    v_pub_norm = verifier_pub_key_hex.strip().lower()
    if producer_pub_key_hex.strip().lower() == v_pub_norm:
        return {"verified": False, "execution_permitted": False, "reason": "SELF_CERTIFICATION_FORBIDDEN"}
    trusted_set = _normalize_trusted_keys(trusted_verifier_keys)
    if not trusted_set or v_pub_norm not in trusted_set:
        return {"verified": False, "execution_permitted": False, "reason": "UNTRUSTED_VERIFIER_KEY"}
    live_ready = all(x is not None for x in (expected_audience, max_age_seconds, nonce_store))
    if not live_ready and not allow_stateless_historical_audit:
        return {"verified": False, "execution_permitted": False, "reason": "MISSING_LIVE_REPLAY_CONTROLS"}
    if nonce_store is not None:
        setattr(nonce_store, "_commit_deferred", True)
    try:
        p_res = _verify_single_envelope(producer_claim_message, producer_pub_key_hex, expected_audience, max_age_seconds, nonce_store, "PRODUCER")
        if not p_res["ok"]:
            return {"verified": False, "execution_permitted": False, "reason": p_res["reason"]}
        v_res = _verify_single_envelope(verifier_check_message, verifier_pub_key_hex, expected_audience, max_age_seconds, nonce_store, "VERIFIER")
        if not v_res["ok"]:
            return {"verified": False, "execution_permitted": False, "reason": v_res["reason"]}
    finally:
        if nonce_store is not None:
            setattr(nonce_store, "_commit_deferred", False)
    emit_m = _EMIT_RE.search(v_res["unsigned_hdr"])
    if "[H::AUD]" not in v_res["unsigned_hdr"] or not emit_m or emit_m.group(1) != "VERIFY_TRACE":
        return {"verified": False, "execution_permitted": False, "reason": "VERIFIER_EMIT_ACTION_INVALID"}
    prod_emit_m = _EMIT_RE.search(p_res["unsigned_hdr"])
    prod_action = prod_emit_m.group(1) if prod_emit_m else ""
    actual_prod_hdr_sha = hashlib.sha256(p_res["hdr"].encode("utf-8")).hexdigest()
    ph_m = _PROD_HDR_SHA_RE.search(v_res["unsigned_hdr"])
    if not ph_m or ph_m.group(1).lower() != actual_prod_hdr_sha:
        return {"verified": False, "execution_permitted": False, "reason": "PRODUCER_HEADER_SHA256_MISMATCH"}
    pt_m, vt_m = _TASK_ID_RE.search(p_res["unsigned_hdr"]), _TASK_ID_RE.search(v_res["unsigned_hdr"])
    if not pt_m or not vt_m or pt_m.group(1) != vt_m.group(1):
        return {"verified": False, "execution_permitted": False, "reason": "TASK_ID_BINDING_MISMATCH"}
    aa_m = _APPROVED_ACT_RE.search(v_res["unsigned_hdr"])
    if not aa_m or not prod_action or aa_m.group(1) != prod_action:
        return {"verified": False, "execution_permitted": False, "reason": "APPROVED_ACTION_MISMATCH"}
    if enforce_producer_header_allowlist:
        allowed_set = set(allowed_producer_header_keys or ()) | {"task_id", "case", "refs", "claims", "agent", "proto", "sha256", "kid", "aud", "ts", "nonce", "aer1_receipt_sha256"}
        body_part = re.sub(r"^(\[H::[A-Z0-9_]+\]\s*)+", "", p_res["unsigned_hdr"])
        body_part = _EMIT_RE.sub("", body_part).strip().rstrip("|").strip()
        for tok in [t.strip() for t in body_part.split("|") if t.strip()]:
            if "=" not in tok or tok.split("=", 1)[0].strip() not in allowed_set:
                return {"verified": False, "execution_permitted": False, "reason": "PRODUCER_HEADER_UNAPPROVED_FIELD"}
    aer1_check = verify_aer1_draft26_receipt(aer1_receipt)
    if aer1_check.get("structural_verdict") != "pass":
        return {"verified": False, "execution_permitted": False, "aer1_structural_verdict": "fail", "reason": f"AER1_INVALID:{aer1_check.get('reason')}"}
    raw_rec = base64.b64decode(aer1_receipt["canonical_bytes"], validate=True)
    rec_body_sha = hashlib.sha256(raw_rec).hexdigest()
    if rec_body_sha != p_res["actual_sha"] or rec_body_sha != v_res["actual_sha"]:
        return {"verified": False, "execution_permitted": False, "reason": "CROSS_LAYER_PAYLOAD_DIGEST_MISMATCH"}
    full_m = _AER1_FULL_RE.search(v_res["hdr"])
    actual_rec_sha = compute_aer1_receipt_sha256(aer1_receipt)
    if not full_m or full_m.group(1).lower() != actual_rec_sha:
        return {"verified": False, "execution_permitted": False, "reason": "VERIFIER_AER1_RECEIPT_SHA256_MISMATCH"}
    outcome = aer1_receipt["verification_status"]
    if outcome != "verified":
        return {"verified": False, "execution_permitted": False, "aer1_structural_verdict": "pass", "aer1_verification_status": outcome, "reason": f"AER1_OUTCOME_NOT_VERIFIED:{outcome}"}
    if nonce_store is not None:
        p_nk, v_nk = p_res["nonce_key"], v_res["nonce_key"]
        if p_nk == v_nk or not nonce_store.add_if_absent(p_nk):
            return {"verified": False, "execution_permitted": False, "reason": "NONCE_REPLAY_DETECTED"}
        if not nonce_store.add_if_absent(v_nk):
            return {"verified": False, "execution_permitted": False, "reason": "NONCE_REPLAY_DETECTED"}
    return {"verified": True, "execution_permitted": live_ready, "approved_action": prod_action, "task_id": pt_m.group(1), "producer_header_sha256": f"sha256:{actual_prod_hdr_sha}", "audit_mode": "live_replay_checked" if live_ready else "historical_offline_stateless", "reason": "DUAL_SIGNED_CLAIM_AND_CHECK_VERIFIED", "aer1_structural_verdict": "pass", "aer1_verification_status": outcome, "payload_sha256": f"sha256:{rec_body_sha}", "aer1_receipt_sha256": f"sha256:{actual_rec_sha}"}

def verify_signed_hekt_and_aer1(
    signed_hekt_message: str,
    pub_key_hex: str,
    aer1_receipt: Dict[str, Any],
    *,
    verifier_check_message: Optional[str] = None,
    verifier_pub_key_hex: Optional[str] = None,
    trusted_verifier_keys: Optional[Union[Dict[str, str], Iterable[str]]] = None,
    require_verified_status: bool = True,
    expected_audience: Optional[str] = None,
    max_age_seconds: Optional[int] = None,
    nonce_store: Optional[SqliteNonceStore] = None,
    allow_stateless_historical_audit: bool = False,
) -> Dict[str, Any]:
    if verifier_check_message is not None or verifier_pub_key_hex is not None:
        if not (verifier_check_message and verifier_pub_key_hex):
            return {"verified": False, "execution_permitted": False, "reason": "INCOMPLETE_VERIFIER_ATTESTATION"}
        return verify_dual_signed_hekt_and_aer1(signed_hekt_message, pub_key_hex, verifier_check_message, verifier_pub_key_hex, aer1_receipt, trusted_verifier_keys=trusted_verifier_keys, expected_audience=expected_audience, max_age_seconds=max_age_seconds, nonce_store=nonce_store, allow_stateless_historical_audit=allow_stateless_historical_audit)
    if aer1_receipt.get("verification_status") == "verified":
        return {"verified": False, "execution_permitted": False, "reason": "SELF_CERTIFICATION_FORBIDDEN"}
    live_ready = all(x is not None for x in (expected_audience, max_age_seconds, nonce_store))
    if not live_ready and not allow_stateless_historical_audit:
        return {"verified": False, "execution_permitted": False, "reason": "MISSING_LIVE_REPLAY_CONTROLS"}
    res = _verify_single_envelope(signed_hekt_message, pub_key_hex, expected_audience, max_age_seconds, nonce_store, "PRODUCER")
    if not res["ok"]:
        return {"verified": False, "execution_permitted": False, "reason": res["reason"]}
    aer1_check = verify_aer1_draft26_receipt(aer1_receipt)
    if aer1_check.get("structural_verdict") != "pass":
        return {"verified": False, "execution_permitted": False, "aer1_structural_verdict": "fail", "reason": f"AER1_INVALID:{aer1_check.get('reason')}"}
    full_m = _AER1_FULL_RE.search(res["hdr"])
    if not full_m or full_m.group(1).lower() != compute_aer1_receipt_sha256(aer1_receipt):
        return {"verified": False, "execution_permitted": False, "reason": "AER1_RECEIPT_SHA256_MISMATCH"}
    outcome = aer1_receipt["verification_status"]
    return {"verified": not require_verified_status, "execution_permitted": False, "aer1_structural_verdict": "pass", "aer1_verification_status": outcome, "reason": f"AER1_OUTCOME_NOT_VERIFIED:{outcome}"}

def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="hekt-verify-receipt")
    p.add_argument("--envelope")
    p.add_argument("--pubkey")
    p.add_argument("--verifier-envelope", default=None)
    p.add_argument("--verifier-pubkey", default=None)
    p.add_argument("--trusted-verifier-pubkey", action="append", default=None)
    p.add_argument("--receipt")
    p.add_argument("--audience", default=None)
    p.add_argument("--max-age", type=int, default=None)
    p.add_argument("--nonce-db", default=None)
    p.add_argument("--allow-stateless-audit", action="store_true")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args(argv)
    if a.self_test:
        from hekt_nova.agent_runtime import SignedAgentEmitter
        from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
        prod = SignedAgentEmitter("producer_selftest", key_id="prod-k1", audience="cli-selftest")
        aud = SignedAgentEmitter("auditor_selftest", key_id="aud-k2", audience="cli-selftest")
        body = '{"case":"cli-selftest-01","decision":"block"}'
        r = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="auditor_selftest", tool_version="3.1.1", tool_scope="cli-selftest", provenance_class="LOGGED BY AGENT", verification_status="verified")
        r_sha = f"sha256:{compute_aer1_receipt_sha256(r)}"
        s_prod = prod.emit_verified("EPI", "CLAIM_RESULT", {"task_id": "cli-selftest-01"}, body=body)
        p_hdr_sha = f"sha256:{hashlib.sha256(s_prod['message'].splitlines()[0].encode('utf-8')).hexdigest()}"
        s_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "cli-selftest-01", "approved_action": "CLAIM_RESULT", "producer_header_sha256": p_hdr_sha, "aer1_receipt_sha256": r_sha}, body=body)
        db = SqliteNonceStore(str(Path(tempfile.mkdtemp()) / "selftest.sqlite3"), retention_seconds=1800)
        res = verify_dual_signed_hekt_and_aer1(s_prod["message"], prod.public_key_hex, s_aud["message"], aud.public_key_hex, r, trusted_verifier_keys={aud.public_key_hex}, expected_audience="cli-selftest", max_age_seconds=300, nonce_store=db)
        print(json.dumps(res, indent=2))
        return 0 if res.get("verified") is True else 1
    if not (a.envelope and a.pubkey and a.receipt):
        p.error("require --envelope, --pubkey, and --receipt (or --self-test)")
    ret = max(900, a.max_age * 2) if a.max_age is not None else 3153600000
    store = SqliteNonceStore(a.nonce_db, retention_seconds=ret) if a.nonce_db else None
    v_env = Path(a.verifier_envelope).read_text("utf-8") if a.verifier_envelope else None
    res = verify_signed_hekt_and_aer1(Path(a.envelope).read_text("utf-8"), a.pubkey.strip(), json.loads(Path(a.receipt).read_text("utf-8")), verifier_check_message=v_env, verifier_pub_key_hex=(a.verifier_pubkey.strip() if a.verifier_pubkey else None), trusted_verifier_keys=a.trusted_verifier_pubkey, expected_audience=a.audience, max_age_seconds=a.max_age, nonce_store=store, allow_stateless_historical_audit=a.allow_stateless_audit)
    print(json.dumps(res, indent=2))
    return 0 if res.get("verified") is True else 1
