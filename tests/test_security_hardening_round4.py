import json, subprocess, sys, threading, urllib.error, urllib.request
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
from hekt_nova.mcp_server import handle_rpc
from hekt_nova.sidecar_proxy import create_sidecar_server
from tools.standalone_aer1_verifier import verify_aer1_standalone

def test_mcp_server_fail_closed_and_sandboxed(tmp_path):
    r_missing = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "verify_hekt_claim", "arguments": {}}}, base_dir=str(tmp_path))
    assert r_missing["error"]["code"] == -32602
    r_nofile = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "verify_hekt_claim", "arguments": {"header": "[H::AUD] claim_id=x -> emit=VERIFY_TRACE", "artifact_path": "missing.txt"}}}, base_dir=str(tmp_path))
    assert r_nofile["error"]["code"] == -32602 and "ARTIFACT_NOT_FOUND" in r_nofile["error"]["message"]
    r_trav = handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "verify_hekt_claim", "arguments": {"header": "[H::AUD] claim_id=x -> emit=VERIFY_TRACE", "artifact_path": "/etc/passwd"}}}, base_dir=str(tmp_path))
    assert r_trav["error"]["code"] == -32050 and "PATH_TRAVERSAL_FORBIDDEN" in r_trav["error"]["message"]
    proc = subprocess.run([sys.executable, "-m", "hekt_nova.mcp_server"], input="{not-valid-json\n", text=True, capture_output=True, check=True)
    assert json.loads(proc.stdout.strip())["error"]["code"] == -32700

def test_sidecar_rejects_oversized_body():
    srv = create_sidecar_server("127.0.0.1", 0, "http://127.0.0.1:9", {"k1": "00" * 32}, "aud-test", max_body_bytes=1024)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/a2a", data=b"x" * 4096, headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            assert False
        except urllib.error.HTTPError as err:
            assert err.code == 413
            assert json.loads(err.read().decode("utf-8"))["error"]["data"]["reason"] == "BODY_TOO_LARGE"
    finally:
        srv.shutdown()

def test_standalone_verifier_anchors_parity():
    anchor_digest = "sha256:" + "ab" * 32
    rec = to_aer1_draft26_receipt(b"hello-world", anchors=[{"type": "git-commit", "digest": anchor_digest}])
    assert verify_aer1_standalone(rec)["anchors"] == "present"
    assert verify_aer1_standalone(rec, trusted_anchor_digests={anchor_digest})["anchors"] == "verified"
    rec_bad = dict(rec)
    rec_bad["anchors"] = [{"type": "git-commit", "digest": "not-a-sha256"}]
    res_bad = verify_aer1_standalone(rec_bad)
    assert res_bad["structural_verdict"] == "fail" and res_bad["reason"] == "INVALID_ANCHOR_FORMAT"
