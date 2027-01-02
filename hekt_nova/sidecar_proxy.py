import argparse
import os
import tempfile
import threading
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional
from hekt_nova.hekt_external_verifier import parse_hekt_header
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.a2a_bridge import HEKT_A2A_MIME, verify_a2a_message, wrap_hekt_a2a_part
from hekt_nova.nonce_store import SqliteNonceStore, ReserveResult
from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
from hekt_nova.delegation_chain import verify_delegation_chain
from hekt_nova.e2e_vault_pipeline import _append_resolution_row
from hekt_nova.reconciler_audit import record_unchecked_claim

def create_sidecar_server(
    listen_host: str,
    listen_port: int,
    upstream_url: str,
    trusted_keys: Dict[str, str],
    expected_audience: str,
    sqlite_db_path: str = ":memory:",
    outbound_emitter: Optional[SignedAgentEmitter] = None,
    ledger_path: Optional[str] = None,
    shadow_mode: bool = False,
    max_body_bytes: int = 1_048_576,
) -> ThreadingHTTPServer:
    """Sidecar HTTP transparente: verifica fail-closed tráfico A2A entrante antes de reenviarlo al agente local."""
    if sqlite_db_path == ":memory:":
        fd, sqlite_db_path = tempfile.mkstemp(prefix="hekt_sidecar_", suffix=".db")
        os.close(fd)
    store_lock = threading.Lock()
    chain_store = SqliteNonceStore(sqlite_db_path, retention_seconds=900)

    class SidecarHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, code: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/audit/aer1":
                receipts = []
                if ledger_path and os.path.exists(ledger_path):
                    with open(ledger_path, "r", encoding="utf-8") as lf:
                        for ln in lf:
                            if ln.strip():
                                receipts.append(ledger_row_to_aer1_receipt(json.loads(ln)))
                self._send_json(200, {"spec": "AER-1", "receipt_schema_version": "0.4", "count": len(receipts), "receipts": receipts})
                return
            req = urllib.request.Request(f"{upstream_url.rstrip('/')}{self.path}", method="GET")
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    body = resp.read()
                    self.send_response(resp.status)
                    self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
            except Exception as exc:
                self._send_json(502, {"error": f"UPSTREAM_UNREACHABLE:{exc}"})

        def do_POST(self):
            rpc_id = None
            try:
                chain_hdr = self.headers.get("X-HEKT-Chain", "").strip()
                if chain_hdr:
                    if len(chain_hdr.encode("utf-8")) > 65536:
                        self._send_json(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32050, "message": "HEKT_BAD_REQUEST:DELEGATION_CHAIN_HEADER_TOO_LARGE", "data": {"reason": "DELEGATION_CHAIN_HEADER_TOO_LARGE"}}})
                        return
                    try:
                        chain_items = json.loads(chain_hdr)
                        with store_lock:
                            if not chain_store.add_if_absent("chain:" + __import__("hashlib").sha256(chain_hdr.encode("utf-8")).hexdigest()):
                                raise PermissionError("REPLAY_DELEGATION_CHAIN")
                            verify_delegation_chain(chain_items, trusted_keys=trusted_keys, nonce_store=chain_store)
                    except Exception as exc:
                        reason = getattr(exc, "reason", str(exc))
                        if ledger_path:
                            cid = __import__("hashlib").sha256(chain_hdr.encode("utf-8")).hexdigest()[:16]
                            first_hdr = str(chain_items[-1]).splitlines()[0] if isinstance(chain_items, list) and chain_items else "INVALID_CHAIN"
                            record_unchecked_claim(claim_header=first_hdr, claim_id=cid, ledger_path=ledger_path)
                            _append_resolution_row(ledger_path, cid, "MISMATCH", "0" * 64, "0" * 64, reason=reason)
                        self._send_json(403, {"jsonrpc": "2.0", "id": None, "error": {"code": hekt_reason_to_jsonrpc_code(reason)[0], "message": f"{hekt_reason_to_jsonrpc_code(reason)[1]}:{reason}", "data": {"reason": reason}}})
                        return
                if self.headers.get("Cookie"):
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "COOKIE_AUTH_FORBIDDEN"}})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > max_body_bytes:
                    self._send_json(413, {"jsonrpc": "2.0", "id": None, "error": {"code": -32050, "message": "HEKT_BAD_REQUEST:BODY_TOO_LARGE", "data": {"reason": "BODY_TOO_LARGE", "max_body_bytes": max_body_bytes}}})
                    return
                raw_body = self.rfile.read(length)
                rpc = json.loads(raw_body.decode("utf-8"))
                rpc_id = rpc.get("id")

                shadow_mismatch = False
                if rpc.get("method") in ("tasks/send", "SendMessage"):
                    msg_obj = rpc.get("params", {}).get("message", {})
                    ver = verify_a2a_message(msg_obj, trusted_keys=trusted_keys, expected_audience=expected_audience)
                    if ver.status != "VALID":
                        if not shadow_mode:
                            self._send_json(403, {
                                "jsonrpc": "2.0",
                                "id": rpc_id,
                                "error": {"code": hekt_reason_to_jsonrpc_code(ver.reason)[0], "message": f"{hekt_reason_to_jsonrpc_code(ver.reason)[1]}:{ver.reason}", "data": {"reason": ver.reason}},
                            })
                            return
                        shadow_mismatch = True
                        if ledger_path:
                            bsha = __import__("hashlib").sha256(raw_body).hexdigest()
                            record_unchecked_claim(claim_header="A2A_SHADOW_UNVERIFIED", claim_id=bsha[:16], ledger_path=ledger_path)
                            _append_resolution_row(ledger_path, bsha[:16], "MISMATCH", bsha, "0" * 64, reason=ver.reason)
                    if not shadow_mismatch:
                        hekt_data = next(p["data"] for p in msg_obj["parts"] if p.get("mimeType") == HEKT_A2A_MIME)
                        parsed, _ = parse_hekt_header(hekt_data.splitlines()[0])
                        kid = parsed.fields.get("kid", "")
                        nonce = parsed.fields.get("nonce", "")
                        with store_lock:
                            res_nonce = SqliteNonceStore(sqlite_db_path).reserve(f"{trusted_keys.get(kid, '')}:{kid}:{nonce}")
                        if res_nonce != ReserveResult.RESERVED:
                            if not shadow_mode:
                                self._send_json(403, {
                                    "jsonrpc": "2.0",
                                    "id": rpc_id,
                                    "error": {"code": hekt_reason_to_jsonrpc_code(res_nonce.value)[0], "message": f"{hekt_reason_to_jsonrpc_code(res_nonce.value)[1]}:{res_nonce.value}", "data": {"reason": res_nonce.value}},
                                })
                                return

                if ledger_path and not shadow_mismatch:
                    body_sha = __import__("hashlib").sha256(raw_body).hexdigest()
                    cid = body_sha[:16]
                    record_unchecked_claim(claim_header="A2A_VERIFIED_ENVELOPE", claim_id=cid, ledger_path=ledger_path)
                    _append_resolution_row(ledger_path, cid, "MATCH", body_sha, body_sha)
                req = urllib.request.Request(
                    f"{upstream_url.rstrip('/')}{self.path}",
                    data=raw_body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    up_data = json.loads(resp.read().decode("utf-8"))
                    if outbound_emitter and isinstance(up_data, dict) and "result" in up_data:
                        signed = outbound_emitter.emit_verified("AUD", "VERIFY_TRACE", {"upstream": "verified"}, body=json.dumps(up_data["result"], sort_keys=True))
                        up_data["result"]["hekt_attestation"] = wrap_hekt_a2a_part(signed["message"])
                    self._send_json(resp.status, up_data)
            except Exception as exc:
                self._send_json(502, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32603, "message": f"SIDECAR_FAIL_CLOSED:{exc}"}})

    return ThreadingHTTPServer((listen_host, listen_port), SidecarHandler)

def main():
    parser = argparse.ArgumentParser(description="HEKT-NOVA v3.0.4 Transparent A2A Sidecar Proxy")
    parser.add_argument("--listen", default="127.0.0.1:8788")
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--audience", default="a2a-prod")
    parser.add_argument("--kid", required=True)
    parser.add_argument("--pubkey", required=True)
    parser.add_argument("--db", default="hekt_sidecar_nonces.db")
    args = parser.parse_args()
    host, port_str = args.listen.split(":")
    srv = create_sidecar_server(host, int(port_str), args.upstream, {args.kid: args.pubkey}, args.audience, args.db)
    print(f"🛡️  HEKT-NOVA Sidecar Proxy listening on http://{host}:{port_str} -> {args.upstream}")
    srv.serve_forever()

if __name__ == "__main__":
    main()


def hekt_reason_to_jsonrpc_code(reason: str) -> tuple[int, str]:
    r = (reason or "").upper()
    if "REPLAY" in r or "NONCE_REUSED" in r:
        return (-32051, "HEKT_REPLAY_NONCE_REUSED")
    if "NONCE_STORE" in r or "UNAVAILABLE" in r:
        return (-32054, "HEKT_NONCE_STORE_UNAVAILABLE")
    if "UNKNOWN_KEY" in r or "REVOKED" in r or "UNTRUSTED" in r:
        return (-32053, "HEKT_KEY_UNTRUSTED_OR_REVOKED")
    return (-32052, "HEKT_INVALID_SIGNATURE")
