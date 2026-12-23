from __future__ import annotations

import base64, hashlib, json, re, time
from typing import Any, Dict, Optional
from hekt_nova.aer1_adapter import verify_aer1_draft26_receipt
from hekt_nova.crypto_signer import verify_header_signature
from hekt_nova.nonce_store import SqliteNonceStore

_SIG_RE = re.compile(r"\s*\|\s*sig=([0-9a-fA-F]{128})\b")
_SHA_RE = re.compile(r"\bsha256=([0-9a-fA-F]{64})\b")
_AER1_FULL_RE = re.compile(r"\baer1_receipt_sha256=(?:sha256:)?([0-9a-fA-F]{64})\b")
_AUD_RE = re.compile(r"\baud=([^\s|]+)")
_TS_RE = re.compile(r"\bts=(\d+)")
_NONCE_RE = re.compile(r"\bnonce=([^\s|]+)")

def compute_aer1_receipt_sha256(receipt: Dict[str, Any]) -> str:
    canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

def extract_ed25519_signing_preimage(header_line: str) -> bytes:
    clean = header_line.strip().splitlines()[0].strip()
    return _SIG_RE.sub("", clean).encode("utf-8")

def verify_signed_hekt_and_aer1(
    signed_hekt_message: str,
    pub_key_hex: str,
    aer1_receipt: Dict[str, Any],
    *,
    require_verified_status: bool = True,
    expected_audience: Optional[str] = None,
    max_age_seconds: Optional[int] = None,
    nonce_store: Optional[SqliteNonceStore] = None,
) -> Dict[str, Any]:
    if not isinstance(signed_hekt_message, str) or not signed_hekt_message.strip():
        return {"verified": False, "reason": "EMPTY_HEKT_MESSAGE"}
    parts = signed_hekt_message.replace("\r\n", "\n").split("\n", 1)
    header_line, body_text = parts[0].strip(), (parts[1] if len(parts) > 1 else "")
    sig_m = _SIG_RE.search(header_line)
    if not sig_m:
        return {"verified": False, "reason": "HEADER_MISSING_ED25519_SIG"}
    preimage_bytes = extract_ed25519_signing_preimage(header_line)
    if not verify_header_signature(preimage_bytes.decode("utf-8"), sig_m.group(1).lower(), pub_key_hex):
        return {"verified": False, "reason": "ED25519_SIGNATURE_INVALID"}
    sha_m = _SHA_RE.search(header_line)
    if not sha_m:
        return {"verified": False, "reason": "HEADER_MISSING_PAYLOAD_SHA256"}
    actual_sha = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
    if sha_m.group(1).lower() != actual_sha:
        return {"verified": False, "reason": "HEADER_PAYLOAD_SHA256_MISMATCH"}
    if expected_audience is not None:
        aud_m = _AUD_RE.search(header_line)
        if not aud_m or aud_m.group(1) != expected_audience:
            return {"verified": False, "reason": "AUDIENCE_MISMATCH"}
    if max_age_seconds is not None:
        ts_m = _TS_RE.search(header_line)
        if not ts_m or abs(int(time.time()) - int(ts_m.group(1))) > max_age_seconds:
            return {"verified": False, "reason": "TIMESTAMP_EXPIRED_OR_FUTURE"}
    aer1_check = verify_aer1_draft26_receipt(aer1_receipt)
    if aer1_check.get("structural_verdict") != "pass":
        return {"verified": False, "aer1_structural_verdict": "fail", "reason": f"AER1_INVALID:{aer1_check.get('reason')}"}
    raw_rec = base64.b64decode(aer1_receipt["canonical_bytes"], validate=True)
    if hashlib.sha256(raw_rec).hexdigest() != actual_sha:
        return {"verified": False, "aer1_structural_verdict": "pass", "reason": "CROSS_LAYER_PAYLOAD_DIGEST_MISMATCH"}
    full_m = _AER1_FULL_RE.search(header_line)
    if not full_m:
        return {"verified": False, "aer1_structural_verdict": "pass", "reason": "MISSING_SIGNED_AER1_RECEIPT_SHA256"}
    actual_rec_sha256 = compute_aer1_receipt_sha256(aer1_receipt)
    if full_m.group(1).lower() != actual_rec_sha256:
        return {"verified": False, "aer1_structural_verdict": "pass", "reason": "AER1_RECEIPT_SHA256_MISMATCH"}
    outcome = aer1_receipt["verification_status"]
    if require_verified_status and outcome != "verified":
        return {"verified": False, "aer1_structural_verdict": "pass", "aer1_attestation_verified": False, "aer1_verification_status": outcome, "reason": f"AER1_OUTCOME_NOT_VERIFIED:{outcome}"}
    if nonce_store is not None:
        nm = _NONCE_RE.search(header_line)
        if not nm:
            return {"verified": False, "reason": "MISSING_NONCE"}
        if not nonce_store.add_if_absent(f"{pub_key_hex}:{nm.group(1)}"):
            return {"verified": False, "reason": "NONCE_REPLAY_DETECTED"}
    live = all(x is not None for x in (expected_audience, max_age_seconds, nonce_store))
    return {"verified": True, "reason": "ED25519_AND_AER1_VERIFIED", "audit_mode": "live_replay_checked" if live else "historical_offline_stateless", "aer1_structural_verdict": "pass", "aer1_attestation_verified": outcome == "verified", "aer1_verification_status": outcome, "payload_sha256": f"sha256:{actual_sha}", "aer1_receipt_sha256": f"sha256:{actual_rec_sha256}", "aer1_metadata_hash": aer1_receipt["metadata_hash"]}

def main(argv=None) -> int:
    import argparse
    from pathlib import Path
    p = argparse.ArgumentParser(prog="hekt-verify-receipt")
    p.add_argument("--envelope")
    p.add_argument("--pubkey")
    p.add_argument("--receipt")
    p.add_argument("--audience", default=None)
    p.add_argument("--max-age", type=int, default=None)
    p.add_argument("--nonce-db", default=None)
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args(argv)
    if a.self_test:
        from hekt_nova.agent_runtime import SignedAgentEmitter
        from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
        em = SignedAgentEmitter("hekt_cli_selftest", key_id="cli-k1", audience="cli-selftest")
        body = '{"case":"cli-selftest-01","decision":"block"}'
        r = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="hekt_cli_selftest", tool_version="3.0.11", tool_scope="cli-selftest", provenance_class="LOGGED BY AGENT", verification_status="verified")
        s = em.emit_verified("AUD", "VERIFY_TRACE", {"case": "cli-selftest-01", "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(r)}"}, body=body)
        res = verify_signed_hekt_and_aer1(s["message"], em.public_key_hex, r, expected_audience="cli-selftest", max_age_seconds=300, nonce_store=SqliteNonceStore(str(Path(__import__("tempfile").mkdtemp())/"selftest.sqlite3")))
        print(json.dumps(res, indent=2))
        return 0 if res.get("verified") is True else 1
    if not (a.envelope and a.pubkey and a.receipt):
        p.error("require --envelope, --pubkey, and --receipt (or --self-test)")
    ret = max(900, a.max_age * 2) if a.max_age is not None else 3153600000
    store = SqliteNonceStore(a.nonce_db, retention_seconds=ret) if a.nonce_db else None
    res = verify_signed_hekt_and_aer1(Path(a.envelope).read_text("utf-8"), a.pubkey.strip(), json.loads(Path(a.receipt).read_text("utf-8")), expected_audience=a.audience, max_age_seconds=a.max_age, nonce_store=store)
    print(json.dumps(res, indent=2))
    return 0 if res.get("verified") is True else 1
