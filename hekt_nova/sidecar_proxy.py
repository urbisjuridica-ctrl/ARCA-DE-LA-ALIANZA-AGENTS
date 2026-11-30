import argparse
import os
import tempfile
import threading
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional
from hekt_external_verifier import parse_hekt_header
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.a2a_bridge import HEKT_A2A_MIME, verify_a2a_message, wrap_hekt_a2a_part
from hekt_nova.nonce_store import SqliteNonceStore, ReserveResult

def create_sidecar_server(
    listen_host: str,
    listen_port: int,
    upstream_url: str,
    trusted_keys: Dict[str, str],
    expected_audience: str,
    sqlite_db_path: str = ":memory:",
    outbound_emitter: Optional[SignedAgentEmitter] = None,
) -> ThreadingHTTPServer:
    """Sidecar HTTP transparente: verifica fail-closed tráfico A2A entrante antes de reenviarlo al agente local."""
    if sqlite_db_path == ":memory:":
        fd, sqlite_db_path = tempfile.mkstemp(prefix="hekt_sidecar_", suffix=".db")
        os.close(fd)
    store_lock = threading.Lock()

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
                if self.headers.get("Cookie"):
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "COOKIE_AUTH_FORBIDDEN"}})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                rpc = json.loads(raw_body.decode("utf-8"))
                rpc_id = rpc.get("id")

                if rpc.get("method") == "tasks/send":
                    msg_obj = rpc.get("params", {}).get("message", {})
                    ver = verify_a2a_message(msg_obj, trusted_keys=trusted_keys, expected_audience=expected_audience)
                    if ver.status != "VALID":
                        self._send_json(403, {
                            "jsonrpc": "2.0",
                            "id": rpc_id,
                            "error": {"code": -32001, "message": "HEKT_SIDECAR_FAIL_CLOSED", "data": {"reason": ver.reason}},
                        })
                        return
                    hekt_data = next(p["data"] for p in msg_obj["parts"] if p.get("mimeType") == HEKT_A2A_MIME)
                    parsed, _ = parse_hekt_header(hekt_data.splitlines()[0])
                    kid = parsed.fields.get("kid", "")
                    nonce = parsed.fields.get("nonce", "")
                    with store_lock:
                        res_nonce = SqliteNonceStore(sqlite_db_path).reserve(f"{trusted_keys.get(kid, '')}:{kid}:{nonce}")
                    if res_nonce != ReserveResult.RESERVED:
                        self._send_json(403, {
                            "jsonrpc": "2.0",
                            "id": rpc_id,
                            "error": {"code": -32001, "message": "HEKT_SIDECAR_FAIL_CLOSED", "data": {"reason": res_nonce.value}},
                        })
                        return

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
