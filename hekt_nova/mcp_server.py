import json, os, sys
from hekt_nova.__version__ import __version__
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
from hekt_nova.hekt_external_verifier import verify_message, sha256_canonical_json
from hekt_nova.reconciler_audit import query_ledger_by_correlation, verify_ledger_chain

def handle_rpc(req: dict) -> dict:
    method = req.get("method", "")
    rid = req.get("id")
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
        params = req.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})
        if name == "verify_hekt_claim":
            path = args.get("artifact_path")
            raw = open(path, "rb").read() if path else None
            res = verify_message(args["header"], canonical_bytes=raw)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(res.__dict__, ensure_ascii=False)}]}}
        if name == "canonical_sha256":
            digest = sha256_canonical_json(args["payload"])
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": digest}]}}
        if name == "query_correlated_ledger":
            ok, info = query_ledger_by_correlation(
                args.get("ledger_path", "witness_ledger.jsonl"),
                task_id=args.get("task_id"),
                grant_id=args.get("grant_id"),
            )
            if ok and isinstance(info, dict) and "rows" in info:
                info["aer1_receipts"] = [ledger_row_to_aer1_receipt(r) for r in info["rows"]]
            return {"jsonrpc": "2.0", "id": rid, "result": {"isError": not ok, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
        if name == "export_aer1_receipts":
            lp = args.get("ledger_path", "witness_ledger.jsonl")
            cid = args.get("claim_id")
            tid = args.get("task_id")
            gid = args.get("grant_id")
            if tid or gid:
                ok, info = query_ledger_by_correlation(lp, task_id=tid, grant_id=gid)
                if not ok:
                    return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
                rows = info.get("rows", [])
            else:
                if not os.path.exists(lp):
                    return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": "LEDGER_NOT_FOUND"}, ensure_ascii=False)}]}}
                ok, info = verify_ledger_chain(lp)
                if not ok:
                    return {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]}}
                with open(lp, "r", encoding="utf-8") as lf:
                    rows = [json.loads(ln) for ln in lf if ln.strip()]
            if cid:
                rows = [r for r in rows if r.get("claim_id") == cid]
            receipts = [ledger_row_to_aer1_receipt(r) for r in rows]
            return {"jsonrpc": "2.0", "id": rid, "result": {"isError": False, "content": [{"type": "text", "text": json.dumps({"receipt_schema_version": "0.4", "count": len(receipts), "receipts": receipts}, ensure_ascii=False)}]}}
    return {"jsonrpc": "2.0", "id": rid, "result": {}}

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = handle_rpc(json.loads(line))
        if resp.get("id") is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    main()
