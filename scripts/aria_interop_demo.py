#!/usr/bin/env python3
import argparse, hashlib, json, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.delegation_chain import emit_root_delegation, extend_delegation_hop
from hekt_nova.hekt_external_verifier import verify_message
from hekt_nova.reconciler_audit import reconcile_claim_and_check, record_unchecked_claim
from hekt_nova.sidecar_proxy import create_sidecar_server, hekt_reason_to_jsonrpc_code

FIXTURE = [
    {"worker_id": "worker-ops-01", "role": "incident_triage_agent", "utilization_pct": 74.0, "risk_level": "low", "human_approval_required": False, "last_action": "read_queue_metrics", "evidence_hash": hashlib.sha256(b"ops-01").hexdigest()},
    {"worker_id": "worker-hr-02", "role": "onboarding_advisory_agent", "utilization_pct": 88.5, "risk_level": "medium", "human_approval_required": True, "last_action": "draft_role_recommendation", "evidence_hash": hashlib.sha256(b"hr-02").hexdigest()},
    {"worker_id": "worker-audit-03", "role": "policy_compliance_agent", "utilization_pct": 61.2, "risk_level": "low", "human_approval_required": False, "last_action": "verify_ledger_continuity", "evidence_hash": hashlib.sha256(b"audit-03").hexdigest()},
]

def c_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()

class MockAria(BaseHTTPRequestHandler):
    def log_message(self, *a): return
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
        res = {"jsonrpc": "2.0", "id": body.get("id", 1), "result": {"provider": "ARIA-synthetic", "protocolVersion": "0.3.0", "remote_enforcement": False, "assessed_workers": len(FIXTURE)}}
        raw = json.dumps(res, sort_keys=True).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

def run_harness(endpoint=None):
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ledger, ndb = str(tmp / "w.jsonl"), str(tmp / "n.sqlite3")
        up = None
        if not endpoint:
            up = ThreadingHTTPServer(("127.0.0.1", 0), MockAria)
            threading.Thread(target=up.serve_forever, daemon=True).start()
            endpoint = f"http://127.0.0.1:{up.server_address[1]}"
        orch = SignedAgentEmitter("hekt_workforce_orch", key_id="custody-k3", audience="aria-interop")
        hop_op = SignedAgentEmitter("human_hr_operator", key_id="op-hr-k1", audience="aria-interop")
        trust = {**orch.trusted_keys, **hop_op.trusted_keys}
        tb = json.loads(Path("trust_bundle.json").read_text(encoding="utf-8"))
        tb["keys"]["custody-k3"]["pub_hex"] = orch.trusted_keys["custody-k3"]
        tb["keys"]["op-hr-k1"] = {"alg": "Ed25519", "pub_hex": hop_op.trusted_keys["op-hr-k1"], "status": "active", "valid_from": "2026-12-01T00:00:00Z", "grace_until": None, "revoked_at": None}
        tbf = tmp / "tb.json"; tbf.write_text(json.dumps(tb), encoding="utf-8")
        px = create_sidecar_server("127.0.0.1", 0, endpoint, trust, expected_audience="aria-interop", ledger_path=ledger)
        threading.Thread(target=px.serve_forever, daemon=True).start()
        px_url = f"http://127.0.0.1:{px.server_address[1]}/a2a"
        c0 = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE", "READ_WORKFORCE_ADVISORY"], body=json.dumps(FIXTURE, sort_keys=True))
        t0 = time.perf_counter()
        vr = verify_message(c0[0], trusted_keys=trust, expected_audience="aria-interop", bundle_path=str(tbf))
        v_ms = round((time.perf_counter() - t0) * 1000, 3)
        c1 = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE", "READ_WORKFORCE_ADVISORY"], body=json.dumps(FIXTURE, sort_keys=True))
        rpc = {"jsonrpc": "2.0", "id": 101, "method": "SendMessage", "params": {"message": {"role": "user", "parts": [{"mimeType": "text/plain", "text": json.dumps(FIXTURE, sort_keys=True)}, wrap_hekt_a2a_part(c1[0])["parts"][0]]}}}
        te = time.perf_counter()
        req = urllib.request.Request(px_url, data=json.dumps(rpc).encode(), headers={"X-HEKT-Chain": json.dumps(c1), "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            aria_out = json.loads(r.read().decode())
        e2e_ms = round((time.perf_counter() - te) * 1000, 3)
        req_h, res_h = c_sha256(FIXTURE), c_sha256({k: v for k, v in aria_out.get("result", {}).items() if k not in ("timestamp", "request_id")})
        u_r = record_unchecked_claim(c1[0], "aria-001", ledger)
        m_r = reconcile_claim_and_check(c1[0], {"artifact": f"sha256:{req_h}", "action": "VERIFY_TRACE"}, ledger)
        blocked = False
        try:
            extend_delegation_hop(c1, orch, "AUD", "ATTEST_ARTIFACT", delegated_scope=["MUTATE_ROLE"], body="unapproved")
        except Exception:
            blocked = True
        op_c = emit_root_delegation(hop_op, "AUD", "ATTEST_ARTIFACT", ["ATTEST_ARTIFACT", "APPROVE_SINGLE_ROLE_CHANGE"], body="approved")
        op_v = verify_message(op_c[0], trusted_keys=trust, expected_audience="aria-interop", bundle_path=str(tbf))
        negs = {}
        try: urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e: negs["replay_nonce"] = json.loads(e.read().decode())["error"]["code"]
        va = verify_message(SignedAgentEmitter("x", key_id="custody-k3", audience="bad").emit_verified("AUD", "VERIFY_TRACE", {}, body="x")["message"], trusted_keys=trust, expected_audience="aria-interop", bundle_path=str(tbf))
        negs["wrong_audience"] = hekt_reason_to_jsonrpc_code(va.reason)[0]
        re_em = SignedAgentEmitter("r", key_id="custody-k2", audience="aria-interop")
        vr2 = verify_message(re_em.emit_verified("AUD", "VERIFY_TRACE", {"ts": "1797765050"}, body="r")["message"], trusted_keys={**trust, **re_em.trusted_keys}, expected_audience="aria-interop", now_ts=1797765050, bundle_path=str(tbf))
        negs["revoked_key"] = hekt_reason_to_jsonrpc_code(vr2.reason)[0]
        px.shutdown()
        if up: up.shutdown()
        return {"spec": "AER-1", "authenticity": {"claim_signed": True, "aria_response_signed": False, "guarantee": "canonical_sha256_integrity_binding"}, "request_hash": req_h, "result_hash": res_h, "forensic_tuple": {"kid": "custody-k3", "standing": vr.key_standing_at_check, "bundle_sha256": vr.trust_bundle_sha256, "verified_at_utc": vr.verified_at_utc}, "two_phase_human_gate": {"phase_a_blocked": blocked, "phase_b_approved": op_v.status == "VALID"}, "negative_matrix": negs, "ledger": {"unchecked": u_r["record_hash"], "reconciled": m_r["record_hash"]}, "latency_ms": {"verify": v_ms, "e2e_http_sqlite": e2e_ms}}

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--endpoint", default=None)
    print(json.dumps(run_harness(p.parse_args().endpoint), indent=2))
