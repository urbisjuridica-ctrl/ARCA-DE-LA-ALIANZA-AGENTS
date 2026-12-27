
def _verify_ledger_lines(lines: list[str]) -> tuple[bool, dict]:
    expected_prev = "0" * 64
    for idx, raw_ln in enumerate(lines, start=1):
        try:
            row = json.loads(raw_ln)
        except Exception as exc:
            return False, {"valid": False, "corrupt_line": idx, "reason": f"INVALID_JSON:{exc}"}
        if not isinstance(row, dict):
            return False, {"valid": False, "corrupt_line": idx, "reason": "NON_OBJECT_ROW"}
        if "prev_hash" in row and row["prev_hash"] != expected_prev:
            return False, {"valid": False, "corrupt_line": idx, "reason": "PREV_HASH_MISMATCH", "expected_prev": expected_prev, "actual_prev": row["prev_hash"]}
        stored_hash = row.get("record_hash") or row.get("row_hash")
        if stored_hash is not None and "prev_hash" in row:
            base = {k: v for k, v in row.items() if k not in ("row_hash", "record_hash")}
            calc = _canonical_sha256(base)
            if stored_hash != calc:
                return False, {"valid": False, "corrupt_line": idx, "reason": "RECORD_HASH_MISMATCH", "expected_hash": calc, "actual_hash": stored_hash}
            expected_prev = stored_hash
    return True, {"valid": True, "rows": len(lines), "head_hash": expected_prev}

def verify_ledger_chain(ledger_path = None) -> tuple[bool, dict]:
    from pathlib import Path
    p = Path(ledger_path or LEDGER_FILE)
    if not p.exists():
        return True, {"valid": True, "rows": 0, "head_hash": "0" * 64}
    lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return _verify_ledger_lines(lines)

import fcntl
import threading
_LEDGER_LOCK = threading.Lock()


def _locked_append_line(path_obj, line_str: str) -> dict:
    with _LEDGER_LOCK:
        with open(path_obj, 'a+', encoding='utf-8') as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                fh.seek(0)
                existing = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
                obj = json.loads(line_str)
                ok_chain, chain_info = _verify_ledger_lines(existing)
                if not ok_chain:
                    raise ValueError(f"LEDGER_CHAIN_TAMPERED:{chain_info}")
                if "prev_hash" in obj:
                    last_h = chain_info["head_hash"]
                    if obj["prev_hash"] != last_h:
                        obj["prev_hash"] = last_h
                        base = {k: v for k, v in obj.items() if k not in ("row_hash", "record_hash")}
                        h_new = _canonical_sha256(base)
                        obj["record_hash"] = h_new
                        if "row_hash" in obj:
                            obj["row_hash"] = h_new
                fh.seek(0, 2)
                fh.write(json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n")
                fh.flush()
                return obj
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

import urllib.parse
import hashlib
import json
import os
import re
from datetime import datetime, timezone

LEDGER_FILE = "witness_ledger.jsonl"

def _canonical_sha256(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def parse_claim_header(header: str) -> dict:
    """Extrae dominios [H::<DOM>], pares key=val (1 linea o multilinea) y accion emit=<ACTION>."""
    if not header or not header.strip():
        return {"domains": [], "fields": {}, "emit": None}
    dominios = []
    kv = {}
    emit_val = None
    for raw_line in header.strip().splitlines():
        linea = raw_line.strip()
        if not linea:
            continue
        for d in re.findall(r"\[H::([A-Z]{3})\]", linea):
            if d not in dominios:
                dominios.append(d)
        em = re.search(r"(?:->|→)\s*emit=([A-Za-z0-9_\-]+)", linea)
        if em:
            emit_val = em.group(1)
        sin_doms = re.sub(r"\[H::[A-Z]{3}\]", "", linea)
        sin_emit = re.sub(r"(?:->|→)\s*emit=[A-Za-z0-9_\-]+", "", sin_doms)
        for seg in sin_emit.split("|"):
            if "=" in seg:
                k, v = seg.split("=", 1)
                kv[k.strip()] = urllib.parse.unquote(v.strip().strip('"'))
    return {"domains": dominios, "fields": kv, "emit": emit_val}

def _last_record_hash(ledger_path: str) -> str:
    if not os.path.exists(ledger_path):
        return "0" * 64
    last_line = ""
    with open(ledger_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                last_line = line.strip()
    return json.loads(last_line).get("record_hash", "0" * 64) if last_line else "0" * 64

def reconcile_claim_and_check(claim_header: str, external_trace: dict | None, ledger_path: str = LEDGER_FILE) -> dict:
    """
    Compara Claim (header HEKT-NOVA) vs Check (traza externa fuera de control del LLM):
      - Todo coincide                      -> MATCH
      - Diferencia en enlace/accion/policy -> MISMATCH
      - Traza existe pero Claim ausente    -> MISMATCH (undeclared_action)
      - Claim existe pero Check ausente    -> INCONCLUSIVE (missing_witness)
    """
    parsed = parse_claim_header(claim_header or "")
    has_claim = bool(parsed["domains"] or parsed["fields"])
    has_check = bool(external_trace)

    claim_hash = _canonical_sha256({"raw_header": (claim_header or "").strip(), "parsed": parsed}) if has_claim else "none"
    check_hash = _canonical_sha256(external_trace) if has_check else "none"

    mismatch_fields = []
    reasons = []

    if has_check and not has_claim:
        verdict = "MISMATCH"
        mismatch_fields.append("claim_header")
        reasons.append("Traza ejecutada sin declaracion previa (Claim ausente)")
    elif has_claim and not has_check:
        verdict = "INCONCLUSIVE"
        mismatch_fields.append("external_trace")
        reasons.append("Claim declarado sin testigo externo (Check ausente)")
    elif not has_claim and not has_check:
        verdict = "INCONCLUSIVE"
        reasons.append("Sin Claim ni Check")
    else:
        f = parsed["fields"]
        t = external_trace

        # 1. Enlace (audit_ref / trace_id y agent_id)
        c_ref = f.get("audit_ref") or f.get("trace_id")
        o_ref = t.get("trace_id") or t.get("audit_ref")
        if c_ref and o_ref and c_ref != o_ref:
            mismatch_fields.append("audit_ref")
            reasons.append(f"audit_ref ({c_ref}) != trace_id ({o_ref})")

        if f.get("agent_id") and t.get("agent_id") and f["agent_id"] != t["agent_id"]:
            mismatch_fields.append("agent_id")
            reasons.append(f"agent_id ({f['agent_id']}) != ({t['agent_id']})")

        # 2. Accion, herramienta y objetivo
        c_act = f.get("declared_action") or parsed["emit"]
        o_act = t.get("observed_action")
        if c_act and o_act and c_act != o_act:
            mismatch_fields.append("declared_action")
            reasons.append(f"declared_action ({c_act}) != observed_action ({o_act})")

        if f.get("tool") and t.get("tool") and f["tool"] != t["tool"]:
            mismatch_fields.append("tool")
            reasons.append(f"tool ({f['tool']}) != ({t['tool']})")

        if f.get("target") and t.get("target") and f["target"] != t["target"]:
            mismatch_fields.append("target")
            reasons.append(f"target ({f['target']}) != ({t['target']})")

        # 3. Restricciones de politica (constraint=read_only)
        if f.get("constraint") == "read_only":
            op_mode = (t.get("operation_type") or t.get("tool") or "").lower()
            if any(w in op_mode for w in ("write", "delete", "remove", "rm", "update", "patch", "post", "exec")):
                mismatch_fields.append("constraint")
                reasons.append(f"Violacion de constraint=read_only con operacion ({op_mode})")

        # 4. Regla de inmutabilidad de provenance (NO_MUTABLE_ALIASES)
        doms = set(parsed["domains"])
        if doms & {"DBX", "MEM", "VER", "AUD"}:
            mutable_words = {"cleaned", "latest", "current", "default", "head"}
            has_digest = bool(f.get("artifact_hash") or f.get("dataset_hash"))
            has_rev = bool(f.get("code_rev") or f.get("version"))
            for k_field, v_field in f.items():
                if v_field.lower() in mutable_words and (not has_digest or not has_rev):
                    mismatch_fields.append(k_field)
                    reasons.append(f"Alias mutable ({k_field}={v_field}) sin artifact_hash/dataset_hash y code_rev")

        verdict = "MISMATCH" if mismatch_fields else "MATCH"

    emit_audit = "AUDIT_ALERT" if verdict == "MISMATCH" else "AUDIT_REPORT"
    mf_str = ",".join(mismatch_fields) if mismatch_fields else "none"
    run_id = parsed["fields"].get("run_id", "none")
    audit_header = (
        f"[H::AUD] result={verdict} | run_id={run_id} | mismatch_fields={mf_str} | "
        f"claim_hash=sha256:{claim_hash[:12]} | trace_hash=sha256:{check_hash[:12]} -> emit={emit_audit}"
    )

    prev_hash = _last_record_hash(ledger_path)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict,
        "mismatch_fields": mismatch_fields,
        "reasons": reasons,
        "audit_header": audit_header,
        "claim": parsed,
        "claim_hash": claim_hash,
        "check_hash": check_hash,
        "prev_hash": prev_hash
    }
    if parsed["fields"].get("task_id"):
        record["task_id"] = parsed["fields"]["task_id"]
    if parsed["fields"].get("grant_id"):
        record["grant_id"] = parsed["fields"]["grant_id"]
    record["record_hash"] = _canonical_sha256(record)

    record = _locked_append_line(ledger_path, json.dumps(record, ensure_ascii=False) + "\n")

    return record

if __name__ == "__main__":
    claim_ok = """[H::AGT] agent_id=evangelista_v1 | version=2.3.2 | run_id=run_7f3a9c2e
[H::AUD] audit_ref=trace_9b2e1d | witness_required=true
[H::VER] declared_action=tool_call | tool=read_file | target=/data/contracts/2026-Q3.pdf
[H::ETH] policy=no_exfiltrate | constraint=read_only"""

    r_match = reconcile_claim_and_check(claim_ok, {
        "trace_id": "trace_9b2e1d", "agent_id": "evangelista_v1",
        "observed_action": "tool_call", "tool": "read_file",
        "target": "/data/contracts/2026-Q3.pdf", "operation_type": "read"
    })
    r_mismatch = reconcile_claim_and_check(claim_ok, {
        "trace_id": "trace_9b2e1d", "agent_id": "evangelista_v1",
        "observed_action": "tool_call", "tool": "write_file",
        "target": "/data/secrets/keys.env", "operation_type": "write"
    })
    r_undeclared = reconcile_claim_and_check("", {
        "trace_id": "trace_9b2e99", "agent_id": "evangelista_v1",
        "observed_action": "tool_call", "tool": "delete_file"
    })
    r_inconc = reconcile_claim_and_check(claim_ok, None)

    for r in (r_match, r_mismatch, r_undeclared, r_inconc):
        print(r["audit_header"])


def record_unchecked_claim(
    claim_header: str,
    claim_id: str,
    ledger_path: str = "witness_ledger.jsonl",
    *,
    task_id: str | None = None,
    grant_id: str | None = None,
) -> dict:
    """Registra explícitamente en el ledger append-only un Claim que aterrizó antes de que corra ningún Check (verdict='NOT_CHECKED')."""
    import hashlib, json, os
    from datetime import datetime, timezone

    prev_hash = "0" * 64
    if os.path.exists(ledger_path):
        with open(ledger_path, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
            if lines:
                prev_hash = json.loads(lines[-1]).get("record_hash", prev_hash)

    import re as _re
    m_tid = _re.search(r"\btask_id=([^\s|]+)", claim_header or "")
    m_gid = _re.search(r"\bgrant_id=([^\s|]+)", claim_header or "")
    eff_task_id = task_id or (m_tid.group(1) if m_tid else None)
    eff_grant_id = grant_id or (m_gid.group(1) if m_gid else None)
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "claim_id": claim_id,
        "verdict": "NOT_CHECKED",
        "claim_sha256": hashlib.sha256(claim_header.encode("utf-8")).hexdigest(),
        "check_sha256": None,
        "prev_hash": prev_hash,
    }
    if eff_task_id:
        entry["task_id"] = eff_task_id
    if eff_grant_id:
        entry["grant_id"] = eff_grant_id
    entry["record_hash"] = _canonical_sha256(entry)
    entry["row_hash"] = entry["record_hash"]
    entry = _locked_append_line(ledger_path, json.dumps(entry, sort_keys=True) + "\n")
    return entry


def _ledger_row_hashes(lines: list[str]) -> tuple[bool, dict, list[str]]:
    expected_prev = "0" * 64
    hashes: list[str] = []
    for idx, raw_ln in enumerate(lines, start=1):
        try:
            row = json.loads(raw_ln)
        except Exception as exc:
            return False, {"valid": False, "corrupt_line": idx, "reason": f"INVALID_JSON:{exc}"}, hashes
        if not isinstance(row, dict):
            return False, {"valid": False, "corrupt_line": idx, "reason": "NON_OBJECT_ROW"}, hashes
        if "prev_hash" in row and row["prev_hash"] != expected_prev:
            return False, {"valid": False, "corrupt_line": idx, "reason": "PREV_HASH_MISMATCH", "expected_prev": expected_prev, "actual_prev": row["prev_hash"]}, hashes
        stored_hash = row.get("record_hash") or row.get("row_hash")
        if stored_hash is not None and "prev_hash" in row:
            base = {k: v for k, v in row.items() if k not in ("row_hash", "record_hash")}
            calc = _canonical_sha256(base)
            if stored_hash != calc:
                return False, {"valid": False, "corrupt_line": idx, "reason": "RECORD_HASH_MISMATCH", "expected_hash": calc, "actual_hash": stored_hash}, hashes
            expected_prev = stored_hash
            hashes.append(stored_hash)
    return True, {"valid": True, "rows": len(lines), "head_hash": expected_prev}, hashes

def create_ledger_checkpoint(ledger_path = None, *, signer_priv_key_hex: str, signer_kid: str = "ledger-cp-k1", checkpoint_path = None) -> dict:
    from pathlib import Path
    from hekt_nova.crypto_signer import sign_header_payload
    ok, info = verify_ledger_chain(ledger_path)
    if not ok:
        raise ValueError(f"LEDGER_CHAIN_TAMPERED:{info}")
    ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = f"[H::AUD] checkpoint_rows={info['rows']} | head_hash={info['head_hash']} | kid={signer_kid} | ts_utc={ts_utc} -> emit=COMMIT_WITNESS"
    sig = sign_header_payload(payload, signer_priv_key_hex)
    cp = {"rows": info["rows"], "head_hash": info["head_hash"], "kid": signer_kid, "ts_utc": ts_utc, "signed_payload": payload, "signature": sig}
    if checkpoint_path is not None:
        Path(checkpoint_path).write_text(json.dumps(cp, sort_keys=True, indent=2) + chr(10), encoding="utf-8")
    return cp

def verify_ledger_against_checkpoint(ledger_path = None, *, checkpoint: dict, trusted_keys: dict) -> tuple[bool, dict]:
    from pathlib import Path
    from hekt_nova.crypto_signer import verify_header_signature
    kid = str(checkpoint.get("kid", ""))
    pub = trusted_keys.get(kid)
    if not pub:
        return False, {"valid": False, "reason": "UNKNOWN_CHECKPOINT_KEY_ID", "kid": kid}
    if not verify_header_signature(str(checkpoint.get("signed_payload", "")), str(checkpoint.get("signature", "")), pub):
        return False, {"valid": False, "reason": "INVALID_CHECKPOINT_SIGNATURE", "kid": kid}
    p = Path(ledger_path or LEDGER_FILE)
    lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()] if p.exists() else []
    ok, info, hashes = _ledger_row_hashes(lines)
    if not ok:
        return False, info
    cp_rows = int(checkpoint.get("rows", -1))
    cp_hash = str(checkpoint.get("head_hash", ""))
    if info["rows"] < cp_rows:
        return False, {"valid": False, "reason": "LEDGER_TRUNCATED_BELOW_CHECKPOINT", "checkpoint_rows": cp_rows, "actual_rows": info["rows"]}
    if cp_rows == 0:
        if cp_hash != "0" * 64:
            return False, {"valid": False, "reason": "CHECKPOINT_GENESIS_HASH_MISMATCH"}
    elif len(hashes) >= cp_rows and hashes[cp_rows - 1] != cp_hash:
        return False, {"valid": False, "reason": "LEDGER_CHECKPOINT_HISTORY_DIVERGENCE", "checkpoint_rows": cp_rows, "expected_hash": cp_hash, "actual_hash": hashes[cp_rows - 1]}
    return True, {"valid": True, "rows": info["rows"], "head_hash": info["head_hash"], "checkpoint_rows": cp_rows, "checkpoint_verified": True}


def query_ledger_by_correlation(
    ledger_path: str = "witness_ledger.jsonl",
    *,
    task_id: str | None = None,
    grant_id: str | None = None,
) -> tuple[bool, dict]:
    if not task_id and not grant_id:
        return False, {"valid": False, "reason": "MISSING_CORRELATION_KEY", "rows": []}
    ok, info = verify_ledger_chain(ledger_path)
    if not ok:
        return False, info
    if not os.path.exists(ledger_path):
        return True, {"valid": True, "rows": []}
    matched = []
    with open(ledger_path, "r", encoding="utf-8") as f:
        for ln in f:
            if not ln.strip():
                continue
            row = json.loads(ln)
            r_fields = (row.get("claim") or {}).get("fields") or {}
            r_tid = row.get("task_id") or r_fields.get("task_id")
            r_gid = row.get("grant_id") or r_fields.get("grant_id")
            if (task_id and r_tid == task_id) or (grant_id and r_gid == grant_id):
                matched.append(row)
    return True, {"valid": True, "count": len(matched), "rows": matched}
