import json, os, sys
from pathlib import Path
from typing import Optional
from hekt_nova.__version__ import __version__
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
from hekt_nova.hekt_external_verifier import verify_message, sha256_canonical_json
from hekt_nova.reconciler_audit import query_ledger_by_correlation, verify_ledger_chain

def _resolve_safe_path(user_path: str, base_dir: Optional[str] = None) -> str:
    import tempfile
    if not isinstance(user_path, str) or not user_path.strip():
        raise ValueError("INVALID_PATH")
    explicit = base_dir or os.getenv("HEKT_MCP_BASE_DIR")
    allowed_roots = [Path(explicit).resolve()] if explicit else [Path(os.getcwd()).resolve(), Path(tempfile.gettempdir()).resolve()]
    candidate = Path(user_path)
    resolved = (allowed_roots[0] / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    if not any(resolved == r or r in resolved.parents for r in allowed_roots):
        raise PermissionError("PATH_TRAVERSAL_FORBIDDEN")
    return str(resolved)

def handle_rpc(req: dict, base_dir: Optional[str] = None) -> dict:
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "INVALID_REQUEST"}}
    method = req.get("method", "")
    rid = req.get("id")
    try:
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "hekt-nova-verifier", "version": __version__}, "capabilities": {"tools": {}}}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
                {"name": "verify_hekt_claim", "description": "Verifica deterministamente una cabecera HEKT-NOVA (VALID/REJECTED/UNVERIFIED) y registra testigo SHA-256.", "inputSchema": {"type": "object", "properties": {"header": {"type": "string"}, "artifact_path": {"type": "string"}}, "required": ["header"]}},
                {"name": "canonical_sha256", "description": "Calcula el digest SHA-256 canónico (NFC/LF/RFC8785) de un objeto JSON.", "inputSchema": {"type": "object", "properties": {"payload": {"type": "object"}}, "required": ["payload"]}},
                {"name": "query_correlated_ledger", "description": "Verifica la cadena prev_hash de un ledger append-only, filtra filas vinculadas por task_id y/o grant_id (fail-closed) y adjunta recibos AER-1 draft-26.", "inputSchema": {"type": "object", "properties": {"ledger_path": {"type": "string"}, "task_id": {"type": "string"}, "grant_id": {"type": "string"}}}},
                {"name": "export_aer1_receipts", "description": "Exporta recibos conformes AER-1 draft-26 (schema 0.4) verificados desde un ledger append-only.", "inputSchema": {"type": "object", "properties": {"ledger_path": {"type": "string"}, "claim_id": {"type": "string"}, "task_id": {"type": "string"}, "grant_id": {"type": "string"}}}},
            ]}}
        if method == "tools/call":
            params = req.get("params")
            if not isinstance(params, dict):
                return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "INVALID_PARAMS"}}
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "INVALID_ARGUMENTS"}}
            if name == "verify_hekt_claim":
                header = args.get("header")
                if not isinstance(header, str) or not header.strip():
                    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "MISSING_REQUIRED_HEADER"}}
                path = args.get("artifact_path")
                raw = None
                if path is not None:
                    safe_path = _resolve_safe_path(path, base_dir=base_dir)
                    if not os.path.isfile(safe_path):
                        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "ARTIFACT_NOT_FOUND"}}
                    with open(safe_path, "rb") as af:
                        raw = af.read()
                res = verify_message(header, canonical_bytes=raw)
                return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(res.__dict__, ensure_ascii=False)}]}}
            if name == "canonical_sha256":
                if "payload" not in args:
                    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "MISSING_REQUIRED_PAYLOAD"}}
                digest = sha256_canonical_json(args["payload"])
                return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": digest}]}}
            if name == "query_correlated_ledger":
                safe_lp = _resolve_safe_path(args.get("ledger_path", "witness_ledger.jsonl"), base_dir=base_dir)
                ok, info = query_ledger_by_correlation(safe_lp, task_id=args.get("task_id"), grant_id=args.get("grant_id"))
                if ok and isinstance(info, dict) and "rows" in info:
                    info["aer1_receipts"] = [ledger_row_to_aer1_receipt(r) for r in info["rows"]]
                return {"jsonrpc": "2.0", "id": rid, "result": {"isError": not ok, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
            if name == "export_aer1_receipts":
                safe_lp = _resolve_safe_path(args.get("ledger_path", "witness_ledger.jsonl"), base_dir=base_dir)
                cid, tid, gid = args.get("claim_id"), args.get("task_id"), args.get("grant_id")
                if tid or gid:
                    ok, info = query_ledger_by_correlation(safe_lp, task_id=tid, grant_id=gid)
                    if not ok:
                        return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
                    rows = info.get("rows", [])
                else:
                    if not os.path.exists(safe_lp):
                        return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": "LEDGER_NOT_FOUND"}, ensure_ascii=False)}]}}
                    ok, info = verify_ledger_chain(safe_lp)
                    if not ok:
                        return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
                    with open(safe_lp, "r", encoding="utf-8") as lf:
                        rows = [json.loads(ln) for ln in lf if ln.strip()]
                if cid:
                    rows = [r for r in rows if r.get("claim_id") == cid]
                receipts = [ledger_row_to_aer1_receipt(r) for r in rows]
                return {"jsonrpc": "2.0", "id": rid, "result": {"isError": False, "content": [{"type": "text", "text": json.dumps({"receipt_schema_version": "0.4", "count": len(receipts), "receipts": receipts}, ensure_ascii=False)}]}}
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"UNKNOWN_TOOL:{name}"}}
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    except PermissionError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32050, "message": f"MCP_ACCESS_DENIED:{exc}"}}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"MCP_FAIL_CLOSED:{exc}"}}

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"PARSE_ERROR:{exc}"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc(req)
        if resp.get("id") is not None or "error" in resp:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    main()
