import base64, json, threading, urllib.error, urllib.request, pytest
from hekt_nova.a2a_server import HektA2AServer
from hekt_nova.governance import evaluate_governance
from hekt_nova.jws_adapter import verify_detached_jws_hekt

def test_governance_blocks_nan_and_duplicate_worker_ids():
    r_nan = evaluate_governance({
        "id": "g-nan",
        "action": "incident_routing",
        "actor": "w1",
        "workers": [{"worker_id": "w1", "delegated_permissions": ["ROUTE_INCIDENT"], "utilization_pct": "NaN"}],
    })
    assert r_nan["execution_authorization"] == "blocked"
    assert "INVALID_UTILIZATION_VALUE" in r_nan["blockers"]

    r_dup = evaluate_governance({
        "id": "g-dup",
        "action": "transfer",
        "actor": "alice",
        "workers": [
            {"worker_id": " alice", "role": "audit", "primary_responsibilities": ["audit"], "utilization_pct": 20, "delegated_permissions": ["ROUTE_INCIDENT"]},
            {"worker_id": "alice ", "role": "Relief", "primary_responsibilities": ["incident_routing"], "utilization_pct": 20, "delegated_permissions": ["ROUTE_INCIDENT"]},
            {"worker_id": "w-src", "role": "Ops", "primary_responsibilities": ["incident_routing"], "utilization_pct": 115, "delegated_permissions": ["ROUTE_INCIDENT"]},
        ],
    })
    assert r_dup["execution_authorization"] == "blocked"
    assert "DUPLICATE_WORKER_ID" in r_dup["blockers"]

def test_a2a_server_rejects_oversized_body():
    gw = HektA2AServer(host="127.0.0.1", port=0, max_body_bytes=1024)
    srv = gw.make_httpd()
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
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

def test_jws_rejects_deeply_nested_protected_header():
    deep = ("[" * 2500) + "1" + ("]" * 2500)
    b64_hdr = base64.urlsafe_b64encode(deep.encode("utf-8")).decode("ascii").rstrip("=")
    with pytest.raises(ValueError, match="MALFORMED_JWS_HEADER"):
        verify_detached_jws_hekt(f"{b64_hdr}..AA", "[H::AUD] claim_id=1 -> emit=VERIFY_TRACE", {"k1": "00" * 32})
