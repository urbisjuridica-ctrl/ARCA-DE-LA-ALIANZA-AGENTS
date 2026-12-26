from datetime import datetime, timezone
from pathlib import Path
import hashlib, json
import threading, time
_NONCE_LOCK = threading.Lock()
from hekt_nova.nonce_store import SqliteNonceStore, get_default_nonce_store, ReserveResult, NonceStore
_DEFAULT_NONCE_STORE = get_default_nonce_store()
_NONCE_LOCK = threading.Lock()
from hekt_nova.crypto_signer import is_valid_ed25519_pubkey
from dataclasses import dataclass
import hashlib, hmac, json, os, re, unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote
from hekt_nova.crypto_signer import verify_header_signature

LEDGER_FILE = "witness_ledger.jsonl"
ALLOWED_DOMAINS: Set[str] = {"AGT", "VER", "AUD", "ETH", "ERR", "DOC", "HER", "EPI"}
HIGH_TRUST_DOMAINS: Set[str] = {"AUD", "ETH", "ERR"}
MUTABLE_ALIASES: Set[str] = {"latest", "cleaned", "current", "default", "head"}
FIXED_FORMAT_KEYS: Set[str] = {"ts", "kid", "nonce", "sig", "sha256", "aud", "code_rev"}
REF_PIN_KEYS: Set[str] = {"artifact_ref", "code_rev", "source_ref"}
RESERVED_KEYS: Set[str] = {"emit", "verdict", "reason", "computed_sha256", "row_hash", "alg"}

DOMAIN_ACTION_MATRIX: Dict[str, Set[str]] = {
    "AGT": {"REGISTER_PRESENCE", "TEACH_SYNTAX", "INTRO", "ACK", "REPLY"},
    "VER": {"CLAIM_CHECK", "ASSERT_FACT", "AUDIT_FILE", "PUBLISH_COMMENT", "PUBLISH_POST"},
    "AUD": {"VERIFY_TRACE", "ATTEST_ARTIFACT", "COMMIT_WITNESS", "PUBLISH_COMMENT", "PUBLISH_POST"},
    "ETH": {"ENFORCE_POLICY", "DECLARE_CONSTRAINT"},
    "ERR": {"FORK_MISMATCH", "REPORT_ERROR", "HALT_AND_LOG"},
    "DOC": {"TEACH_SYNTAX", "INDEX_REPO"},
    "HER": {"OPEN_DIALOGUE", "ACKNOWLEDGE_CRITIQUE"},
    "EPI": {"ASSERT", "HYPOTHESIZE", "REPORT"},
}

HEADER_RE = re.compile(r"^(\[H::[A-Z]{3}\]) (.+) -> emit=([A-Z0-9_]+)\Z")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")
SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
SIG_RE = re.compile(r"^[0-9a-f]{128}\Z")
BAD_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")

@dataclass
class ParsedHeader:
    domains: List[str]
    fields: Dict[str, str]
    action: str
    canonical_unsigned: str

@dataclass
class VerificationResult:
    status: str  # "VALID" | "WELL_FORMED" | "REJECTED" | "UNVERIFIED"
    reason: str
    domains: Optional[List[str]] = None
    action: Optional[str] = None
    computed_sha256: Optional[str] = None
    row_hash: Optional[str] = None
    key_standing_at_check: Optional[str] = None
    trust_bundle_sha256: Optional[str] = None
    verified_at_utc: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False, sort_keys=True)

def decode_and_normalize_value(raw_val: str) -> Tuple[Optional[str], Optional[str]]:
    if BAD_PCT_RE.search(raw_val):
        return None, "INVALID_PERCENT_ENCODING"
    try:
        decoded = unquote(raw_val, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        return None, "INVALID_UTF8_ENCODING"
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Zs") and ord(ch) != 0x20 for ch in decoded) or any(ord(ch) in (0x034F, 0x2800, 0x3164, 0xFFA0) or (0x180B <= ord(ch) <= 0x180F) or (ord(ch) & 0xFFFF) in (0xFFFE, 0xFFFF) or (0xFE00 <= ord(ch) <= 0xFE0F) or (0xE0100 <= ord(ch) <= 0xE01EF) or (0xE0000 <= ord(ch) <= 0xE007F) for ch in decoded):
        return None, "CONTROL_OR_FORMAT_CHAR_IN_VALUE"
    norm = unicodedata.normalize("NFC", decoded)
    if norm != norm.strip():
        return None, "NON_CANONICAL_SPACING"
    return norm, None

def _check_body_lines(lines: List[str]) -> Optional[str]:
    fence = None
    for ln in lines[1:]:
        if fence is None:
            m = re.match(r"^( {0,3})(`{3,}|~{3,})(.*)\Z", ln)
            if m:
                if "[H::" in m.group(3):
                    return "EMBEDDED_HEADER_IN_BODY"
                fence = (m.group(2)[0], len(m.group(2)))
                continue
            if "[H::" in ln:
                return "EMBEDDED_HEADER_IN_BODY"
        else:
            m = re.match(r"^ {0,3}(`{3,}|~{3,})[ \t]*\Z", ln)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1]:
                fence = None
    return "UNCLOSED_CODE_FENCE" if fence else None

def parse_hekt_header(message: str) -> Tuple[Optional[ParsedHeader], Optional[str]]:
    if not message:
        return None, "EMPTY_MESSAGE"
    if message[0].isspace():
        return None, "LEADING_WHITESPACE"
    lines = message.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first_line = lines[0]
    if not first_line:
        return None, "EMPTY_MESSAGE"
    if first_line[-1].isspace():
        return None, "TRAILING_WHITESPACE"
    body_err = _check_body_lines(lines)
    if body_err:
        return None, body_err
    match = HEADER_RE.match(first_line)
    if not match:
        dom_probe = re.match(r"^\[H::([A-Z]{3})\]", first_line)
        if dom_probe and dom_probe.group(1) not in ALLOWED_DOMAINS:
            return None, "UNKNOWN_DOMAIN"
        return None, "INVALID_HEADER_SYNTAX"
    raw_domain, raw_kv_section, action = match.groups()
    domain = raw_domain[4:7]
    if domain not in ALLOWED_DOMAINS:
        return None, "UNKNOWN_DOMAIN"
    fields: Dict[str, str] = {}
    unsigned_tokens: List[str] = []
    for token in raw_kv_section.split(" | "):
        if token != token.strip() or not token:
            return None, "NON_CANONICAL_SPACING"
        if "=" in token and any(x != x.strip() for x in token.split("=", 1)):
            return None, "NON_CANONICAL_SPACING"
        if token.startswith("[H::"):
            return None, "MULTIPLE_PRIMARY_TAGS"
        if "=" not in token:
            return None, "MALFORMED_KV_PAIR"
        k_clean, v_clean = token.split("=", 1)
        if "=" in token and any(x != x.strip() for x in token.split("=", 1)):
            return None, "NON_CANONICAL_SPACING"
        if token.startswith("[H::"):
            return None, "MULTIPLE_PRIMARY_TAGS"
        if k_clean != k_clean.strip() or v_clean != v_clean.strip():
            return None, "NON_CANONICAL_SPACING"
        if not k_clean or not v_clean:
            return None, "EMPTY_KEY_OR_VALUE"
        if not KEY_RE.match(k_clean):
            return None, "INVALID_KEY_NAME"
        if k_clean in RESERVED_KEYS:
            return None, "RESERVED_KEY_NAME"
        if "sig" in fields:
            return None, "MISPLACED_SIGNATURE_FIELD"
        if k_clean in fields:
            return None, "DUPLICATE_KEY"
        if "[H::" in v_clean:
            return None, "RAW_TAG_IN_VALUE"
        if any(sep in v_clean for sep in ("|", "=", "->")):
            return None, "UNESCAPED_DELIMITER"
        if k_clean in FIXED_FORMAT_KEYS and "%" in v_clean:
            return None, "PERCENT_ENCODING_FORBIDDEN_IN_FIXED_FIELD"
        norm_val, dec_err = decode_and_normalize_value(v_clean)
        if dec_err or norm_val is None:
            return None, dec_err or "DECODE_ERROR"
        fields[k_clean] = norm_val
        if k_clean != "sig":
            unsigned_tokens.append(f"{k_clean}={v_clean}")
    canonical_unsigned = f"[H::{domain}] {' | '.join(unsigned_tokens)} -> emit={action}"
    return ParsedHeader(domains=[domain], fields=fields, action=action, canonical_unsigned=canonical_unsigned), None

def is_action_allowed(header: ParsedHeader, authenticated_agent: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    allowed_union = set().union(*(DOMAIN_ACTION_MATRIX.get(d, set()) for d in header.domains))
    if header.action not in allowed_union:
        return False, "ACTION_NOT_ALLOWED_FOR_DOMAIN"
    declared_agent = header.fields.get("agent")
    if authenticated_agent and declared_agent and declared_agent != authenticated_agent:
        return False, "AGENT_IDENTITY_MISMATCH"
    for k, v in header.fields.items():
        if k in REF_PIN_KEYS and not re.match(r"^sha256:[0-9a-f]{64}\Z", v):
            return False, f"UNPINNED_REFERENCE:{k}={v}"
    return True, None

def verify_sha256_evidence(declared_hash: Optional[str], canonical_bytes: Optional[bytes]) -> Tuple[str, Optional[str], Optional[str]]:
    if not declared_hash:
        return "UNVERIFIED", None, "MISSING_SHA256"
    norm = declared_hash.strip().removeprefix("sha256:")
    if not SHA256_RE.match(norm):
        return "REJECTED", None, "INVALID_SHA256_FORMAT"
    if canonical_bytes is None:
        return "UNVERIFIED", None, "MISSING_CANONICAL_EVIDENCE"
    computed = hashlib.sha256(canonical_bytes).hexdigest()
    if not hmac.compare_digest(norm, computed):
        return "REJECTED", computed, "SHA256_MISMATCH"
    return "VALID", computed, None

def _append_witness_row(res: VerificationResult, header_line: str) -> str:
    prev_hash = "0" * 64
    if os.path.exists(LEDGER_FILE):
        with open(LEDGER_FILE, "rb") as f:
            lines = f.read().splitlines()
            if lines:
                prev_hash = hashlib.sha256(lines[-1]).hexdigest()
    rec = {"timestamp": datetime.now(timezone.utc).isoformat(), "status": res.status, "reason": res.reason, "header": header_line, "computed_sha256": res.computed_sha256, "prev_hash": prev_hash}
    rec["row_hash"] = hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with open(LEDGER_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec["row_hash"]

def verify_message(message: str, canonical_bytes: Optional[bytes] = None, authenticated_agent: Optional[str] = None, active_head_rev: Optional[str] = None, trusted_keys: Optional[Dict[str, str]] = None, expected_audience: Optional[str] = None, seen_nonces: Optional[Set[str]] = None, nonce_store: Optional[NonceStore] = None, now_ts: Optional[int] = None, max_clock_skew: int = 300, bundle_path: str = "trust_bundle.json") -> VerificationResult:
    parsed, parse_err = parse_hekt_header(message)
    if parse_err or parsed is None:
        res = VerificationResult(status="REJECTED", reason=parse_err or "PARSE_ERROR")
    else:
        allowed, auth_err = is_action_allowed(parsed, authenticated_agent=authenticated_agent)
        if not allowed:
            res = VerificationResult(status="REJECTED", reason=auth_err or "FORBIDDEN_ACTION", domains=parsed.domains, action=parsed.action)
        elif active_head_rev and parsed.fields.get("code_rev") and parsed.fields["code_rev"] != active_head_rev:
            res = VerificationResult(status="REJECTED", reason="SUPERSEDED_REV", domains=parsed.domains, action=parsed.action)
        elif any(ln.strip() for ln in message.replace("\r\n", "\n").split("\n")[1:]) and "sha256" not in parsed.fields:
            res = VerificationResult(status="REJECTED", reason="BODY_SHA256_REQUIRED", domains=parsed.domains, action=parsed.action)
        elif expected_audience and parsed.fields.get("aud") != expected_audience:
            res = VerificationResult(status="REJECTED", reason="AUDIENCE_MISMATCH", domains=parsed.domains, action=parsed.action)
        elif "ts" in parsed.fields and not re.fullmatch(r"[1-9][0-9]{0,9}\Z", parsed.fields["ts"]):
            res = VerificationResult(status="REJECTED", reason="INVALID_TIMESTAMP_FORMAT", domains=parsed.domains, action=parsed.action)
        elif "ts" in parsed.fields and abs((int(time.time()) if now_ts is None else now_ts) - int(parsed.fields["ts"])) > max_clock_skew:
            res = VerificationResult(status="REJECTED", reason="EXPIRED_OR_FUTURE_TIMESTAMP", domains=parsed.domains, action=parsed.action)
        elif "nonce" in parsed.fields and ((seen_nonces is not None and parsed.fields["nonce"] in seen_nonces) or (seen_nonces is None and nonce_store is None and _DEFAULT_NONCE_STORE.contains(f"{(trusted_keys or {}).get(parsed.fields.get('kid',''),'')}:{parsed.fields.get('kid','')}:{parsed.fields['nonce']}"))):
            res = VerificationResult(status="REJECTED", reason="REPLAY_DETECTED", domains=parsed.domains, action=parsed.action)
        else:
            sig_verified = False
            if any(d in HIGH_TRUST_DOMAINS for d in parsed.domains) and "sig" not in parsed.fields:
                res = VerificationResult(status="REJECTED", reason="SIGNATURE_REQUIRED_FOR_DOMAIN", domains=parsed.domains, action=parsed.action)
            elif "sig" in parsed.fields or "kid" in parsed.fields or trusted_keys is not None:
                kid, sig = parsed.fields.get("kid"), parsed.fields.get("sig")
                _chk_clock = int(time.time()) if now_ts is None else int(now_ts)
                _tb_chk = evaluate_trust_bundle_key(kid, int(parsed.fields.get("ts", "0")), bundle_path=bundle_path, now_ts=_chk_clock) if kid and str(parsed.fields.get("ts", "0")).isdigit() else None
                if trusted_keys is None and _tb_chk and _tb_chk.get("pub_hex"):
                    trusted_keys = {kid: _tb_chk["pub_hex"]}
                _revoked_now = bool(_tb_chk and _tb_chk.get("key_standing_at_check") == "revoked")
                if not sig:
                    res = VerificationResult(status="REJECTED", reason="MISSING_SIGNATURE", domains=parsed.domains, action=parsed.action)
                elif not SIG_RE.match(sig):
                    res = VerificationResult(status="REJECTED", reason="INVALID_SIGNATURE_FORMAT", domains=parsed.domains, action=parsed.action)
                elif _revoked_now:
                    res = VerificationResult(status="REJECTED", reason="KEY_REVOKED_AT_SIGNING_TIME", domains=parsed.domains, action=parsed.action)
                elif not kid or not trusted_keys or kid not in trusted_keys:
                    res = VerificationResult(status="REJECTED", reason="UNKNOWN_KEY_ID", domains=parsed.domains, action=parsed.action)
                elif not is_valid_ed25519_pubkey(trusted_keys[kid]):
                    res = VerificationResult(status="REJECTED", reason="SMALL_ORDER_PUBLIC_KEY", domains=parsed.domains, action=parsed.action)
                elif not verify_header_signature(parsed.canonical_unsigned, sig, trusted_keys[kid]):
                    res = VerificationResult(status="REJECTED", reason="SIGNATURE_MISMATCH", domains=parsed.domains, action=parsed.action)
                else:
                    sig_verified, res = True, VerificationResult(status="VALID", reason="VERIFIED_WITH_ED25519", domains=parsed.domains, action=parsed.action)
            else:
                res = VerificationResult(status="WELL_FORMED", reason="SYNTAX_AND_POLICY_WELL_FORMED", domains=parsed.domains, action=parsed.action)
            if res.status != "REJECTED" and ("AUD" in parsed.domains or "sha256" in parsed.fields):
                body_part = "\n".join(message.replace("\r\n", "\n").split("\n")[1:])
                ev_bytes = canonical_bytes if canonical_bytes is not None else (canonicalize_text_bytes(body_part) if body_part.strip() else None)
                ev_status, digest, ev_err = verify_sha256_evidence(parsed.fields.get("sha256"), ev_bytes)
                if ev_status != "VALID":
                    res = VerificationResult(status=ev_status, reason=ev_err or "EVIDENCE_CHECK_FAILED", domains=parsed.domains, action=parsed.action, computed_sha256=digest)
                else:
                    res = VerificationResult(status="VALID", reason="VERIFIED_WITH_ED25519_AND_SHA256" if sig_verified else "VERIFIED_WITH_SHA256", domains=parsed.domains, action=parsed.action, computed_sha256=digest)
            if res.status in ("VALID", "WELL_FORMED") and "nonce" in parsed.fields:
                with _NONCE_LOCK:
                    if seen_nonces is not None:
                        seen_nonces.add(parsed.fields["nonce"])
                    else:
                        nk = f"{(trusted_keys or {}).get(parsed.fields.get('kid',''),'')}:{parsed.fields.get('kid','')}:{parsed.fields['nonce']}"
                        rr = (nonce_store or _DEFAULT_NONCE_STORE).reserve(nk)
                        if rr == ReserveResult.DUPLICATE:
                            res = VerificationResult(status='REJECTED', reason='REPLAY_DETECTED', domains=parsed.domains, action=parsed.action)
                        elif rr != ReserveResult.RESERVED:
                            res = VerificationResult(status='REJECTED', reason='NONCE_STORE_UNAVAILABLE', domains=parsed.domains, action=parsed.action)
    first_ln = message.replace("\r\n", "\n").split("\n")[0] if message else ""
    res.row_hash = _append_witness_row(res, first_ln)
    if '_tb_chk' in locals() and _tb_chk:
        res.key_standing_at_check = _tb_chk.get('key_standing_at_check')
        res.trust_bundle_sha256 = _tb_chk.get('trust_bundle_sha256')
        res.verified_at_utc = _tb_chk.get('verified_at_utc')
    return res

def verify_external_execution(hekt_claim_header: str, target_filepath: str, observed_action: str, expected_sha256: Optional[str] = None, active_head_rev: Optional[str] = None) -> dict:
    raw = open(target_filepath, "rb").read() if os.path.exists(target_filepath) else None
    res = verify_message(hekt_claim_header, canonical_bytes=raw, active_head_rev=active_head_rev)
    if res.action and res.action != observed_action:
        res.status, res.reason = "REJECTED", f"ACTION_MISMATCH:{res.action}!={observed_action}"
    return {"verdict": "MATCH" if res.status in ("VALID", "WELL_FORMED", "UNVERIFIED") and raw is not None else "MISMATCH", "status": res.status, "reason": res.reason, "mismatches": [] if res.status != "REJECTED" and raw is not None else [res.reason], "row_hash": res.row_hash}

def _normalize_strings(obj: Any) -> Any:
    if isinstance(obj, str):
        return unicodedata.normalize("NFC", obj)
    if isinstance(obj, list):
        return [_normalize_strings(i) for i in obj]
    if isinstance(obj, dict):
        return {unicodedata.normalize("NFC", str(k)): _normalize_strings(v) for k, v in obj.items()}
    return obj

def canonicalize_json_bytes(data: Any) -> bytes:
    return json.dumps(_normalize_strings(data), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")

def canonicalize_text_bytes(text: str) -> bytes:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).encode("utf-8")

def sha256_canonical_json(data: Any) -> str:
    return hashlib.sha256(canonicalize_json_bytes(data)).hexdigest()

def sha256_canonical_text_file(file_path: str | Path) -> str:
    return hashlib.sha256(canonicalize_text_bytes(Path(file_path).read_text(encoding="utf-8"))).hexdigest()


def evaluate_trust_bundle_key(kid: str, msg_ts: int, bundle_path: str = "trust_bundle.json", now_ts: Optional[int] = None, historical_mode: bool = False) -> dict:
    p = Path(bundle_path)
    check_ts = int(msg_ts) if now_ts is None else int(now_ts)
    if not p.exists():
        return {"kid": kid, "key_standing_at_check": "active", "trust_bundle_sha256": None, "verified_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    raw = p.read_bytes()
    b_sha = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw.decode("utf-8"))
    kinfo = data.get("keys", {}).get(kid)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not kinfo:
        return {"kid": kid, "key_standing_at_check": "untrusted", "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso}
    rev_at = kinfo.get("revoked_at")
    if rev_at:
        rev_epoch = int(datetime.fromisoformat(rev_at.replace("Z", "+00:00")).timestamp())
        effective_ts = msg_ts if historical_mode else max(msg_ts, check_ts)
        if effective_ts >= rev_epoch:
            return {"kid": kid, "key_standing_at_check": "revoked", "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso, "pub_hex": kinfo.get("pub_hex")}
        return {"kid": kid, "key_standing_at_check": "active", "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso, "pub_hex": kinfo.get("pub_hex")}
    grace_until = kinfo.get("grace_until")
    if grace_until:
        grace_epoch = int(datetime.fromisoformat(grace_until.replace("Z", "+00:00")).timestamp())
        effective_ts = msg_ts if historical_mode else max(msg_ts, check_ts)
        if effective_ts <= grace_epoch:
            return {"kid": kid, "key_standing_at_check": "grace", "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso, "pub_hex": kinfo.get("pub_hex")}
        return {"kid": kid, "key_standing_at_check": "revoked", "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso, "pub_hex": kinfo.get("pub_hex")}
    return {"kid": kid, "key_standing_at_check": kinfo.get("status", "active"), "trust_bundle_sha256": b_sha, "verified_at_utc": now_iso, "pub_hex": kinfo.get("pub_hex")}
