from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256
import base64, hashlib, json
from hekt_nova.governance import POLICY_REVISION, evaluate_governance, evaluate_governance_with_receipt

def _workers():
    return [
        {"worker_id": "w-ops", "role": "Operations", "primary_responsibilities": ["sla_monitoring", "incident_routing"], "utilization_pct": 118, "delegated_permissions": ["READ_INCIDENT_QUEUE"], "human_approval_required": False},
        {"worker_id": "w-hr", "role": "People", "primary_responsibilities": ["sla_monitoring", "role_change"], "utilization_pct": 75, "delegated_permissions": ["DRAFT_ROLE_CHANGE", "EXECUTE_ROLE_CHANGE"], "human_approval_required": True},
        {"worker_id": "w-aud", "role": "Audit", "primary_responsibilities": ["audit", "incident_routing"], "utilization_pct": 34, "delegated_permissions": ["ROUTE_INCIDENT"], "human_approval_required": False},
    ]

def test_audit_separation_and_whole_excess():
    r_aud = evaluate_governance({"id": "g1", "action": "transfer", "actor": "w-aud", "workers": _workers()})
    assert r_aud["execution_authorization"] == "blocked"
    assert "INDEPENDENT_REVIEW_CONFLICT" in r_aud["blockers"]

    w_fit = _workers() + [{"worker_id": "w-rel", "role": "Relief", "primary_responsibilities": ["incident_routing"], "utilization_pct": 82, "delegated_permissions": ["ROUTE_INCIDENT"]}]
    r_fit = evaluate_governance({"id": "g2", "action": "transfer", "actor": "w-rel", "workers": w_fit})
    assert r_fit["execution_authorization"] == "permitted_in_model"

def test_accountability_and_human_approval():
    r_sla = evaluate_governance({"id": "g3", "action": "sla_monitoring", "actor": "w-ops", "owners": ["vp-ops", "hr"], "workers": _workers()})
    assert r_sla["execution_authorization"] == "blocked"
    assert r_sla["legacy_decision"] == "escalate"
    assert r_sla["resolution_pathways"][0]["target"] is None

    r_exec = evaluate_governance({"id": "g4", "action": "execute", "actor": "w-hr", "workers": _workers()})
    assert r_exec["execution_authorization"] == "blocked"
    assert "APPROVAL_MISSING" in r_exec["blockers"]

def test_receipt_includes_inputs():
    out = evaluate_governance_with_receipt({"id": "g5", "action": "draft", "actor": "w-hr", "workers": _workers()})
    rec = out["aer1_receipt"]
    raw = base64.b64decode(rec["canonical_bytes"], validate=True)
    assert f"sha256:{hashlib.sha256(raw).hexdigest()}" == rec["output_hash"]
    assert json.loads(raw)["policy_revision"] == POLICY_REVISION

from hekt_nova.governance import DISPATCH_REVOKED_ERROR_CODE, verify_dispatch_boundary

def test_dispatch_boundary_revocation_and_revision_drift():
    scenario = {"id": "g6", "action": "execute", "actor": "w-hr", "approval": "simulated_valid", "workers": _workers()}

    ok = verify_dispatch_boundary(scenario, enqueued_grant_revision=3, current_grant_revision=3, grant_id="gr-101", kid="custody-k3")
    assert ok["execution_authorization"] == "permitted_in_model"
    assert ok["dispatch_check"]["error_code"] == 0

    rev_grant = verify_dispatch_boundary(scenario, enqueued_grant_revision=3, current_grant_revision=4, grant_id="gr-101", revoked_grant_ids=["gr-101"], kid="custody-k3")
    assert rev_grant["execution_authorization"] == "blocked"
    assert "HEKT_GRANT_REVOKED_AT_DISPATCH" in rev_grant["blockers"]
    assert rev_grant["dispatch_check"]["error_code"] == DISPATCH_REVOKED_ERROR_CODE

    rev_kid = verify_dispatch_boundary(scenario, enqueued_grant_revision=3, current_grant_revision=4, grant_id="gr-102", kid="custody-k2", revoked_kids=["custody-k2"])
    assert rev_kid["execution_authorization"] == "blocked"
    assert "HEKT_GRANT_REVOKED_AT_DISPATCH" in rev_kid["blockers"]

    drift = verify_dispatch_boundary(scenario, enqueued_grant_revision=3, current_grant_revision=4, grant_id="gr-103", kid="custody-k3")
    assert drift["execution_authorization"] == "blocked"
    assert "HEKT_GRANT_REVISION_DRIFT" in drift["blockers"]

from hekt_nova.a2a_bridge import verify_a2a_handoff

def test_a2a_handoff_correlation_and_anti_replay():
    import hashlib, json
    req = {"jsonrpc": "2.0", "id": "req-77", "method": "tasks/get", "params": {"id": "task-99"}}
    ok_res = {
        "jsonrpc": "2.0",
        "id": "req-77",
        "result": {"kind": "task", "id": "task-99", "status": {"state": "completed"}, "artifacts": [{"parts": [{"kind": "text", "text": "COMPLETED_OK: routed to vendor-A"}]}]},
    }
    exp_hash = "sha256:" + hashlib.sha256(json.dumps(ok_res, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    nonces = set()
    v1 = verify_a2a_handoff(req, ok_res, expected_task_id="task-99", expected_marker="COMPLETED_OK", expected_result_hash=exp_hash, nonce="n-1", seen_nonces=nonces)
    assert v1["verified"] is True and v1["request_hash"].startswith("sha256:")

    v_replay = verify_a2a_handoff(req, ok_res, expected_task_id="task-99", expected_marker="COMPLETED_OK", expected_result_hash=exp_hash, nonce="n-1", seen_nonces=nonces)
    assert v_replay["verified"] is False and v_replay["error_code"] == -32051

    assert verify_a2a_handoff(req, ok_res, expected_task_id="task-99", expected_marker="COMPLETED_OK", expected_result_hash=exp_hash)["reason"] == "MISSING_NONCE_REPLAY_CONTROLS"
    assert verify_a2a_handoff(req, ok_res, expected_task_id="task-99", expected_marker="COMPLETED_OK", nonce="n-2", seen_nonces=nonces)["reason"] == "MISSING_EXPECTED_RESULT_HASH"

    attacker_res = {**ok_res, "result": {**ok_res["result"], "artifacts": [{"parts": [{"kind": "text", "text": "COMPLETED_OK: routed to attacker-B"}]}]}}
    bad_sub = verify_a2a_handoff(req, attacker_res, expected_task_id="task-99", expected_marker="COMPLETED_OK", expected_result_hash=exp_hash, nonce="n-2", seen_nonces=nonces)
    assert bad_sub["verified"] is False and bad_sub["reason"] == "RESULT_HASH_MISMATCH" and "n-2" not in nonces

    bad_rpc = verify_a2a_handoff(req, {**ok_res, "id": "req-other"}, expected_task_id="task-99", expected_marker="COMPLETED_OK", nonce="n-3", seen_nonces=nonces, require_committed_result_hash=False)
    assert bad_rpc["verified"] is False and bad_rpc["reason"] == "RPC_ID_MISMATCH"

    bad_task = verify_a2a_handoff(req, {**ok_res, "result": {**ok_res["result"], "id": "task-wrong"}}, expected_task_id="task-99", expected_marker="COMPLETED_OK", nonce="n-4", seen_nonces=nonces, require_committed_result_hash=False)
    assert bad_task["verified"] is False and bad_task["reason"] == "TASK_ID_MISMATCH"

    no_marker = verify_a2a_handoff(req, {**ok_res, "result": {"kind": "task", "id": "task-99", "status": {"state": "completed"}}}, expected_task_id="task-99", expected_marker="COMPLETED_OK", nonce="n-5", seen_nonces=nonces, require_committed_result_hash=False)
    assert no_marker["verified"] is False and no_marker["reason"] == "MISSING_EXPECTED_MARKER"

from hekt_nova.aer1_adapter import to_aer1_draft26_receipt, verify_aer1_draft26_receipt

def test_aer1_draft26_cold_verifier_pass_and_tamper():
    rec = to_aer1_draft26_receipt(b'{"case":"cold-check-ok"}', tool_name="hekt_test", tool_version="3.0.7", tool_scope="unit")
    v = verify_aer1_draft26_receipt(rec)
    assert v["structural_verdict"] == "pass"
    assert v["id_verdict"] == "unverified"
    assert v["anchors"] == "absent"

    tampered = {**rec, "canonical_bytes": "eyJjYXNlIjoiY29sZC1jaGVjay1ubyJ9"}
    v_bad = verify_aer1_draft26_receipt(tampered)
    assert v_bad["structural_verdict"] == "fail"
    assert v_bad["reason"] == "OUTPUT_HASH_MISMATCH"

from hekt_nova.nonce_store import RedisNonceStore, ReserveResult, get_default_nonce_store

def test_redis_nonce_store_atomic_and_fail_closed():
    class FakeRedis:
        def __init__(self):
            self.data = {}
        def exists(self, k):
            return 1 if k in self.data else 0
        def set(self, k, v, nx=False, ex=None):
            if nx and k in self.data:
                return None
            self.data[k] = (v, ex)
            return True

    store = RedisNonceStore(FakeRedis(), retention_seconds=120)
    assert store.retention_seconds == 900
    assert store.reserve("nonce-alpha") == ReserveResult.RESERVED
    assert store.contains("nonce-alpha") is True
    assert store.reserve("nonce-alpha") == ReserveResult.DUPLICATE
    assert store.add_if_absent("nonce-alpha") is False

    class BrokenRedis:
        def exists(self, k): raise ConnectionError("down")
        def set(self, k, v, nx=False, ex=None): raise ConnectionError("down")

    broken = RedisNonceStore(BrokenRedis())
    assert broken.reserve("nonce-beta") == ReserveResult.STORE_UNAVAILABLE
    assert broken.contains("nonce-beta") is True

    via_env = get_default_nonce_store(redis_url="redis://127.0.0.1:6399/0")
    assert isinstance(via_env, RedisNonceStore)
    assert via_env.reserve("nonce-gamma") == ReserveResult.STORE_UNAVAILABLE

import base64
from hekt_nova.trust_store import DynamicTrustBundle

def test_dynamic_trust_bundle_rotation_jwks_and_revocation():
    pub_k1 = "cdd0bfe86373a95b246f29e3346edfd3d80b478aaa8392b3dc5b7e8bb89849e0"
    pub_k2_raw = bytes.fromhex("11" * 32)
    jwk_x = base64.urlsafe_b64encode(pub_k2_raw).decode("ascii").rstrip("=")

    state = {"doc": {"keys": {"custody-k1": {"public_key_hex": pub_k1, "status": "active"}}}}
    bundle = DynamicTrustBundle(lambda: state["doc"], ttl_seconds=60)

    assert bundle.get_public_key("custody-k1", now=1000) == pub_k1
    assert bundle.get_public_key("custody-k2", now=1001) is None

    state["doc"] = {"keys": [{"kty": "OKP", "crv": "Ed25519", "kid": "custody-k2", "x": jwk_x}]}
    assert bundle.get_public_key("custody-k2", now=1002) == pub_k2_raw.hex()

    bundle.revoke("custody-k2")
    assert bundle.get_public_key("custody-k2", now=1003) is None

import json
from examples.openai_agents_sdk.hekt_openai_guard import hekt_verified_tool
from hekt_nova.aer1_adapter import verify_aer1_draft26_receipt
from hekt_nova.crypto_signer import generate_keypair

def test_openai_agents_sdk_dropin_guard_and_aer1_receipt(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "openai_aer1.jsonl"

    from hekt_nova.governance import issue_human_approval_token
    h_priv, h_pub = generate_keypair()
    @hekt_verified_tool(tool_name="release_payment", private_key_hex=priv, public_key_hex=pub, require_human_approval=True, trusted_approver_keys={"op": h_pub}, receipt_log_path=log_file)
    def release_payment(invoice_id: str) -> dict:
        return {"invoice_id": invoice_id, "paid": True}

    tok = issue_human_approval_token(approval_id="a1", approver_id="op", approver_priv_key_hex=h_priv, action="release_payment", params={"args": [], "kwargs": {"invoice_id": "INV-99"}})
    out = release_payment(invoice_id="INV-99", _human_approval=tok)
    assert out == {"invoice_id": "INV-99", "paid": True}

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    check = verify_aer1_draft26_receipt(json.loads(lines[0]))
    assert check["structural_verdict"] == "pass"

    try:
        release_payment(invoice_id="INV-100", _human_approved=False)
        assert False, "Expected fail-closed block"
    except PermissionError:
        pass

from examples.google_adk.hekt_adk_callbacks import HektAdkToolGuard

def test_google_adk_dropin_callbacks_and_aer1_receipt(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "adk_aer1.jsonl"
    from hekt_nova.governance import issue_human_approval_token
    h_priv, h_pub = generate_keypair()
    guard = HektAdkToolGuard(private_key_hex=priv, public_key_hex=pub, require_human_approval=True, trusted_approver_keys={"op": h_pub}, receipt_log_path=log_file)
    tok = issue_human_approval_token(approval_id="a2", approver_id="op", approver_priv_key_hex=h_priv, action="provision_cluster", params={"nodes": 3})

    blocked = guard.before_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c1"})
    assert blocked is not None and blocked["status"] == "blocked"

    revoked = guard.before_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c2", "human_approval": tok, "grant_revoked": True})
    assert revoked is not None and revoked["error_code"] == -32056

    tok3 = issue_human_approval_token(approval_id="a2b", approver_id="op", approver_priv_key_hex=h_priv, action="provision_cluster", params={"nodes": 3})
    allowed = guard.before_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c3", "human_approval": tok3})
    assert allowed is None
    guard.after_tool_callback("provision_cluster", {"nodes": 3}, {"call_id": "c3"}, {"cluster_id": "gke-09"})

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert verify_aer1_draft26_receipt(json.loads(lines[0]))["structural_verdict"] == "pass"

import base64
from examples.langgraph_eu_ai_act.hekt_langgraph_guard import hekt_langgraph_node

def test_langgraph_dropin_chained_aer1_receipts_and_fail_closed(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "lg_aer1.jsonl"

    @hekt_langgraph_node(node_name="step_one", private_key_hex=priv, public_key_hex=pub, receipt_log_path=log_file)
    def step_one(state: dict) -> dict:
        return {"classified": True}

    from hekt_nova.governance import issue_human_approval_token
    h_priv, h_pub = generate_keypair()
    @hekt_langgraph_node(node_name="step_two", private_key_hex=priv, public_key_hex=pub, require_human_approval=True, trusted_approver_keys={"op": h_pub}, receipt_log_path=log_file)
    def step_two(state: dict) -> dict:
        return {"committed": True}

    s1 = step_one({"case": "LG-1"})
    tok = issue_human_approval_token(approval_id="a3", approver_id="op", approver_priv_key_hex=h_priv, action="step_two", params={k: v for k, v in s1.items() if not k.startswith("_")})
    s2 = step_two({**s1, "human_approval": tok})
    assert s2["committed"] is True

    recs = [json.loads(line) for line in log_file.read_text(encoding="utf-8").strip().splitlines()]
    assert len(recs) == 2
    assert all(verify_aer1_draft26_receipt(r)["structural_verdict"] == "pass" for r in recs)
    step2_payload = json.loads(base64.b64decode(recs[1]["canonical_bytes"]).decode("utf-8"))
    assert step2_payload["prev_receipt_hash"] == recs[0]["metadata_hash"]

    try:
        step_two({"case": "LG-2", "human_approved": False})
        assert False, "Expected fail-closed block"
    except PermissionError:
        pass

from examples.crewai_guard.hekt_crewai_guard import HektCrewAIGuard

def test_crewai_dropin_audit_separation_and_aer1_receipt(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "crewai_aer1.jsonl"
    guard = HektCrewAIGuard(private_key_hex=priv, public_key_hex=pub, receipt_log_path=log_file)

    try:
        guard.authorize_task(
            task_id="T-1",
            agent_id="auditor",
            agent_responsibilities=["independent_review", "incident_routing"],
            delegated_permissions=["ROUTE_INCIDENT"],
            action="transfer",
        )
        assert False, "Expected INDEPENDENT_REVIEW_CONFLICT block"
    except PermissionError as exc:
        assert "INDEPENDENT_REVIEW_CONFLICT" in str(exc)

    guard.authorize_task(
        task_id="T-2",
        agent_id="ops",
        agent_responsibilities=["incident_routing"],
        delegated_permissions=["ROUTE_INCIDENT"],
        action="incident_routing",
    )
    guard.task_callback({"task_id": "T-2", "agent": "ops", "raw": "Routed"})

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert verify_aer1_draft26_receipt(json.loads(lines[0]))["structural_verdict"] == "pass"

from examples.mcp_audit_wrapper.hekt_mcp_audit_proxy import HektMcpAuditWrapper

def test_mcp_audit_wrapper_allowlist_approval_and_aer1_receipt(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "mcp_aer1.jsonl"
    calls = []

    def upstream(req: dict) -> dict:
        calls.append(req["id"])
        return {"jsonrpc": "2.0", "id": req["id"], "result": {"ok": True}}

    from hekt_nova.governance import issue_human_approval_token
    h_priv, h_pub = generate_keypair()
    proxy = HektMcpAuditWrapper(
        upstream,
        private_key_hex=priv,
        public_key_hex=pub,
        allowed_tools={"read_file", "merge_pr"},
        approval_required_tools={"merge_pr"},
        trusted_approver_keys={"op": h_pub},
        receipt_log_path=log_file,
    )

    blocked_tool = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "exec_shell"}})
    assert blocked_tool["error"]["code"] == -32050
    assert calls == []

    blocked_unapproved = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "merge_pr", "arguments": {"pr": 12}}})
    assert blocked_unapproved["error"]["code"] == -32056
    assert calls == []

    tok = issue_human_approval_token(approval_id="a4", approver_id="op", approver_priv_key_hex=h_priv, action="merge_pr", params={"pr": 12})
    ok_res = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "merge_pr", "arguments": {"pr": 12}}}, human_approval=tok)
    assert ok_res["result"]["ok"] is True
    assert calls == [3]

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert verify_aer1_draft26_receipt(json.loads(lines[0]))["structural_verdict"] == "pass"

from examples.claude_agent_sdk.hekt_claude_hooks import HektClaudeAgentHooks

def test_claude_agent_sdk_dropin_hooks_and_aer1_receipt(tmp_path):
    priv, pub = generate_keypair()
    log_file = tmp_path / "claude_aer1.jsonl"
    from hekt_nova.governance import issue_human_approval_token
    h_priv, h_pub = generate_keypair()
    hooks = HektClaudeAgentHooks(private_key_hex=priv, public_key_hex=pub, allowed_tools={"Read", "Bash"}, trusted_approver_keys={"op": h_pub}, receipt_log_path=log_file)

    denied_tool = hooks.pre_tool_use({"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}}, tool_use_id="t1")
    assert denied_tool["hookSpecificOutput"]["permissionDecision"] == "deny"

    denied_unapproved = hooks.pre_tool_use({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}, tool_use_id="t2")
    assert denied_unapproved["hookSpecificOutput"]["permissionDecision"] == "deny"

    tok = issue_human_approval_token(approval_id="a5", approver_id="op", approver_priv_key_hex=h_priv, action="Bash", params={"command": "ls"}, task_id="t3")
    allowed = hooks.pre_tool_use({"tool_name": "Bash", "tool_input": {"command": "ls"}, "human_approval": tok}, tool_use_id="t3")
    assert allowed["hookSpecificOutput"]["permissionDecision"] == "allow"
    hooks.post_tool_use({"tool_name": "Bash", "tool_response": {"stdout": "ok"}}, tool_use_id="t3")

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert verify_aer1_draft26_receipt(json.loads(lines[0]))["structural_verdict"] == "pass"

from hekt_nova.a2a_bridge import build_a2a_agent_card, validate_a2a_agent_card

def test_a2a_v030_agent_card_schema_and_tags_validation():
    card = build_a2a_agent_card(
        name="HEKT-NOVA Test Agent",
        description="Strict v0.3.0 schema check",
        url="https://example.org",
        skills=[{"id": "custom-skill", "name": "Custom", "description": "Tests auto tags"}],
    )
    res = validate_a2a_agent_card(card)
    assert res["valid"] is True
    assert res["errors"] == []
    assert card["protocolVersion"] == "0.3.0"
    assert card["skills"][0]["tags"] == ["hekt-nova", "verifiable-audit"]

    broken = dict(card)
    broken["skills"] = [{"id": "s1", "name": "S1", "description": "Missing tags"}]
    bad_res = validate_a2a_agent_card(broken)
    assert bad_res["valid"] is False
    assert "SKILL_0_MISSING_OR_EMPTY_TAGS" in bad_res["errors"]

from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.receipt_verifier import verify_signed_hekt_and_aer1

def test_end_to_end_ed25519_and_aer1_self_contained_vector():
    emitter = SignedAgentEmitter("hekt_external_auditor", key_id="audit-k1", audience="interop-test")
    canonical_payload = '{"case":"interop-vector-01","decision":"block","reason":"audit_independence"}'
    receipt = to_aer1_draft26_receipt(
        canonical_payload.encode("utf-8"),
        tool_name="hekt_external_auditor",
        tool_version="3.0.9",
        tool_scope="interop-vector",
        provenance_class="LOGGED BY AGENT",
        verification_status="verified",
    )
    signed = emitter.emit_verified(
        "AUD",
        "VERIFY_TRACE",
        {"task_id": "interop-01", "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(receipt)}"},
        body=canonical_payload,
    )
    assert signed["status"] == "VALID"

    ok = verify_signed_hekt_and_aer1(signed["message"], emitter.public_key_hex, receipt, allow_stateless_historical_audit=True)
    assert ok["verified"] is False and ok["reason"] == "SELF_CERTIFICATION_FORBIDDEN"
    import hashlib
    aud2 = SignedAgentEmitter("aud2", key_id="a2", audience="interop-test")
    p_sha_1 = f"sha256:{hashlib.sha256(signed['message'].splitlines()[0].encode('utf-8')).hexdigest()}"
    s2 = aud2.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "interop-01", "approved_action": "VERIFY_TRACE", "producer_header_sha256": p_sha_1, "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(receipt)}"}, body=canonical_payload)
    ok2 = verify_signed_hekt_and_aer1(signed["message"], emitter.public_key_hex, receipt, verifier_check_message=s2["message"], verifier_pub_key_hex=aud2.public_key_hex, trusted_verifier_keys={aud2.public_key_hex}, allow_stateless_historical_audit=True)
    assert ok2["verified"] is True and ok2["payload_sha256"] == receipt["output_hash"]

    # 1-byte tamper in signed payload fails closed immediately
    tampered_msg = signed["message"].replace('"block"', '"allow"')
    bad = verify_signed_hekt_and_aer1(tampered_msg, emitter.public_key_hex, receipt, verifier_check_message=s2["message"], verifier_pub_key_hex=aud2.public_key_hex, trusted_verifier_keys={aud2.public_key_hex}, allow_stateless_historical_audit=True)
    assert bad["verified"] is False and bad["reason"] == "PRODUCER_PAYLOAD_SHA256_MISMATCH"

from hekt_nova.a2a_bridge import parse_a2a_challenge

def test_parse_a2a_challenge_fail_closed_prevents_prefix_doubling():
    # 1. Ambiguous external prefix without explicit `challenge:` key must fail closed
    ambiguous = {
        "role": "user",
        "parts": [{"kind": "text", "text": "ARIA-HELLO:tok-987654; stateless ACK only"}],
    }
    res_amb = parse_a2a_challenge(ambiguous)
    assert res_amb["valid"] is False
    assert res_amb["reason"] == "MISSING_EXPLICIT_CHALLENGE"
    assert res_amb["error_code"] == -32602

    # 2. Explicit `challenge:<token>` inside prose extracts clean token without prefix
    explicit_text = {
        "role": "user",
        "parts": [{"kind": "text", "text": "Hello; challenge:tok-987654; stateless ACK only"}],
    }
    res_txt = parse_a2a_challenge(explicit_text)
    assert res_txt["valid"] is True
    assert res_txt["challenge"] == "tok-987654"
    assert res_txt["source"] == "text_part"

    # 3. Structured DataPart `challenge` extracts cleanly
    structured = {
        "role": "user",
        "parts": [{"kind": "data", "data": {"challenge": "tok_structured_01"}}],
    }
    res_data = parse_a2a_challenge(structured)
    assert res_data["valid"] is True
    assert res_data["challenge"] == "tok_structured_01"
    assert res_data["source"] == "data_part"

    # 4. Multiple conflicting challenges fail closed
    conflict = {
        "role": "user",
        "parts": [{"kind": "text", "text": "challenge:tok-111111 challenge:tok-222222"}],
    }
    res_conf = parse_a2a_challenge(conflict)
    assert res_conf["valid"] is False
    assert res_conf["reason"] == "AMBIGUOUS_MULTIPLE_CHALLENGES"

def test_cli_and_standalone_aer1_verifier():
    from hekt_nova.receipt_verifier import main as cli_main
    from tools.standalone_aer1_verifier import verify_aer1_standalone
    assert cli_main(["--self-test"]) == 0
    rec = to_aer1_draft26_receipt(
        b'{"case":"standalone-01","decision":"block"}',
        tool_name="standalone_test",
        tool_version="3.0.7",
        tool_scope="offline",
        provenance_class="LOGGED BY AGENT",
    )
    ok = verify_aer1_standalone(rec)
    assert ok["structural_verdict"] == "pass"
    tampered = dict(rec, output_hash="sha256:" + "0" * 64)
    assert verify_aer1_standalone(tampered)["structural_verdict"] == "fail"

def test_aer1_draft26_verifiable_anchors_and_receipt_url():
    anchor_digest = "sha256:" + "a" * 64
    url = "https://example.org"
    rec = to_aer1_draft26_receipt(
        b'{"case":"anchor-01","decision":"allow"}',
        tool_name="anchor_test",
        tool_version="3.0.7",
        tool_scope="anchored-audit",
        provenance_class="LOGGED BY AGENT",
        anchors=[{"type": "witness_ledger", "digest": anchor_digest}],
        receipt_url=url,
    )
    res_present = verify_aer1_draft26_receipt(rec)
    assert res_present["structural_verdict"] == "pass"
    assert res_present["anchors"] == "present"
    assert res_present["id_verdict"] == "unverified"

    res_verified = verify_aer1_draft26_receipt(
        rec,
        expected_receipt_url=url,
        trusted_anchor_digests={anchor_digest},
    )
    assert res_verified["structural_verdict"] == "pass"
    assert res_verified["anchors"] == "verified"
    assert res_verified["id_verdict"] == "verified"

    bad_rec = dict(rec, anchors=[{"type": "witness_ledger", "digest": "sha256:invalid"}])
    assert verify_aer1_draft26_receipt(bad_rec)["structural_verdict"] == "fail"

def test_v309_security_audit_hardening_negative_cases():
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_signed_hekt_and_aer1
    from hekt_nova.a2a_server import HektA2AServer, main as a2a_main
    from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
    from tools.standalone_aer1_verifier import verify_aer1_standalone

    assert callable(a2a_main)
    em = SignedAgentEmitter("auditor_v309", key_id="k309", audience="audit-prod")
    body = '{"tool":"auditoría","result":"ok"}'
    forged = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="auditoría", provenance_class="EXECUTED BY TRUSTED AUDITOR", verification_status="verified")
    signed_unbound = em.emit_verified("AUD", "VERIFY_TRACE", {"case": "unbound"}, body=body)
    assert verify_signed_hekt_and_aer1(signed_unbound["message"], em.public_key_hex, forged)["verified"] is False

    failed_rec = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="auditoría", verification_status="verification failed")
    signed_failed = em.emit_verified("AUD", "VERIFY_TRACE", {"aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(failed_rec)}"}, body=body)
    res_fail = verify_signed_hekt_and_aer1(signed_failed["message"], em.public_key_hex, failed_rec, allow_stateless_historical_audit=True)
    assert res_fail["verified"] is False and res_fail["aer1_structural_verdict"] == "pass"

    assert verify_aer1_standalone(failed_rec)["structural_verdict"] == "pass"
    assert ledger_row_to_aer1_receipt({"verdict": "MISMATCH"})["verification_status"] == "verification failed"
    assert ledger_row_to_aer1_receipt({"verdict": "REJECTED"})["verification_status"] == "rejected with a reason"

    srv = HektA2AServer()
    bad_rpc = srv.handle_rpc({"jsonrpc": "2.0", "id": "1", "method": "tasks/send", "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "[H::AUD] tampered -> emit=X"}]}}})
    assert "error" in bad_rpc and bad_rpc["error"]["code"] == -32052

def test_v3010_rejects_post_sign_status_mutation_and_same_id_forgery():
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    em = SignedAgentEmitter("auditor_v3010", key_id="k3010", audience="audit-prod")
    body = '{"case":"tamper-test","decision":"block"}'
    rec_f = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verification failed")
    s_f = em.emit_verified("AUD", "VERIFY_TRACE", {"aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec_f)}"}, body=body)
    assert verify_signed_hekt_and_aer1(s_f["message"], em.public_key_hex, dict(rec_f, verification_status="verified"))["reason"] in ("AER1_RECEIPT_SHA256_MISMATCH", "SELF_CERTIFICATION_FORBIDDEN")
    rec_o = to_aer1_draft26_receipt(body.encode("utf-8"), provenance_class="LOGGED BY AGENT", verification_status="verified")
    s_id = em.emit_verified("AUD", "VERIFY_TRACE", {"aer1_receipt_id": rec_o["id"]}, body=body)
    assert verify_signed_hekt_and_aer1(s_id["message"], em.public_key_hex, rec_o)["reason"] in ("MISSING_SIGNED_AER1_RECEIPT_SHA256", "SELF_CERTIFICATION_FORBIDDEN")
    forged = dict(rec_o, provenance_class="EXECUTED BY TRUSTED AUDITOR")
    assert verify_signed_hekt_and_aer1(s_id["message"], em.public_key_hex, forged)["verified"] is False

def test_v3011_nonce_retention_scales_with_max_age_and_never_expires_when_omitted(tmp_path):
    import json, time
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import main as cli_main, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    em = SignedAgentEmitter("auditor_v3011", key_id="k3011", audience="audit-prod")
    body = '{"case":"retention-test","decision":"allow"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    s = em.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "ret-01", "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec)}"}, body=body)
    env_p, rec_p, db_p = tmp_path / "e.txt", tmp_path / "r.json", tmp_path / "n.sqlite3"
    env_p.write_text(s["message"], "utf-8")
    rec_p.write_text(json.dumps(rec), "utf-8")
    aud = SignedAgentEmitter("auditor_v3011_check", key_id="a3011", audience="audit-prod")
    import hashlib; p_sha_r = f"sha256:{hashlib.sha256(s['message'].splitlines()[0].encode('utf-8')).hexdigest()}"
    s_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "ret-01", "approved_action": "VERIFY_TRACE", "producer_header_sha256": p_sha_r, "aer1_receipt_sha256": f"sha256:{compute_aer1_receipt_sha256(rec)}"}, body=body)
    aud_p = tmp_path / "a.txt"
    aud_p.write_text(s_aud["message"], "utf-8")
    assert cli_main(["--envelope", str(env_p), "--pubkey", em.public_key_hex, "--verifier-envelope", str(aud_p), "--verifier-pubkey", aud.public_key_hex, "--trusted-verifier-pubkey", aud.public_key_hex, "--receipt", str(rec_p), "--audience", "audit-prod", "--max-age", "86400", "--nonce-db", str(db_p)]) == 0
    assert cli_main(["--envelope", str(env_p), "--pubkey", em.public_key_hex, "--verifier-envelope", str(aud_p), "--verifier-pubkey", aud.public_key_hex, "--trusted-verifier-pubkey", aud.public_key_hex, "--receipt", str(rec_p), "--audience", "audit-prod", "--max-age", "86400", "--nonce-db", str(db_p)]) == 1
    st = SqliteNonceStore(str(db_p), retention_seconds=172800)
    nonce = s["message"].split("nonce=")[1].split(" ")[0]
    assert st.contains(f"{em.public_key_hex}:{nonce}", now_ts=int(time.time()) + 3600) is True

def test_a2a_card_rejects_unsupported_protocol_version():
    from hekt_nova.a2a_bridge import build_a2a_agent_card, validate_a2a_agent_card
    card = build_a2a_agent_card("Test", "Desc", "https://example.org")
    assert validate_a2a_agent_card(card)["valid"] is True
    bad = dict(card, protocolVersion="9.9")
    res = validate_a2a_agent_card(bad)
    assert res["valid"] is False and "UNSUPPORTED_PROTOCOL_VERSION" in res["errors"]

def test_v310_enforces_dual_independent_signatures_and_mandatory_replay_controls(tmp_path):
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_dual_signed_hekt_and_aer1, verify_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    prod = SignedAgentEmitter("prod_v310", key_id="p1", audience="prod-env")
    aud = SignedAgentEmitter("aud_v310", key_id="a2", audience="prod-env")
    body = '{"claim":"tests passed, 500/500"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    r_sha = f"sha256:{compute_aer1_receipt_sha256(rec)}"
    import hashlib; m_prod = prod.emit_verified("EPI", "CLAIM_TESTS", {"task_id": "t310", "aer1_receipt_sha256": r_sha}, body=body)["message"]
    p_sha_310 = f"sha256:{hashlib.sha256(m_prod.splitlines()[0].encode('utf-8')).hexdigest()}"
    m_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "t310", "approved_action": "CLAIM_TESTS", "producer_header_sha256": p_sha_310, "aer1_receipt_sha256": r_sha}, body=body)["message"]
    assert verify_signed_hekt_and_aer1(m_prod, prod.public_key_hex, rec, allow_stateless_historical_audit=True)["reason"] == "SELF_CERTIFICATION_FORBIDDEN"
    assert verify_dual_signed_hekt_and_aer1(m_prod, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex})["reason"] == "MISSING_LIVE_REPLAY_CONTROLS"
    short_db = SqliteNonceStore(str(tmp_path / "short.sqlite3"), retention_seconds=900)
    assert verify_dual_signed_hekt_and_aer1(m_prod, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=86400, nonce_store=short_db)["reason"] == "INSUFFICIENT_NONCE_RETENTION"
    ok_db = SqliteNonceStore(str(tmp_path / "ok.sqlite3"), retention_seconds=172800)
    ok = verify_dual_signed_hekt_and_aer1(m_prod, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=86400, nonce_store=ok_db)
    assert ok["verified"] is True and ok["execution_permitted"] is True

def test_v311_rejects_untrusted_ephemeral_verifier_key_and_reject_action_verb(tmp_path):
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_dual_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    prod = SignedAgentEmitter("prod_v311", key_id="p1", audience="prod-env")
    sybil_fake_aud = SignedAgentEmitter("sybil_aud", key_id="fake2", audience="prod-env")
    real_aud = SignedAgentEmitter("real_aud", key_id="real2", audience="prod-env")
    body = '{"claim":"500/500 tests passed"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    r_sha = f"sha256:{compute_aer1_receipt_sha256(rec)}"
    m_prod = prod.emit_verified("EPI", "CLAIM_TESTS", {"aer1_receipt_sha256": r_sha}, body=body)["message"]
    m_sybil = sybil_fake_aud.emit_verified("AUD", "VERIFY_TRACE", {"aer1_receipt_sha256": r_sha}, body=body)["message"]
    db = SqliteNonceStore(str(tmp_path / "n.sqlite3"), retention_seconds=1800)
    r1 = verify_dual_signed_hekt_and_aer1(m_prod, prod.public_key_hex, m_sybil, sybil_fake_aud.public_key_hex, rec, trusted_verifier_keys={real_aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=300, nonce_store=db)
    assert r1["verified"] is False and r1["reason"] == "UNTRUSTED_VERIFIER_KEY"
    m_reject = real_aud.emit_verified("AUD", "REJECT_ACTION", {"aer1_receipt_sha256": r_sha}, body=body)["message"]
    r2 = verify_dual_signed_hekt_and_aer1(m_prod, prod.public_key_hex, m_reject, real_aud.public_key_hex, rec, trusted_verifier_keys={real_aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=300, nonce_store=db)
    assert r2["verified"] is False and r2["reason"] == "VERIFIER_EMIT_ACTION_INVALID"

def test_v312_rejects_action_or_task_retargeting_and_field_smuggling(tmp_path):
    import hashlib, json
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_dual_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    from examples.mini_swarm_pilot.run_swarm_pilot import run_auditor_subprocess
    from hekt_nova.crypto_signer import generate_keypair
    prod = SignedAgentEmitter("prod_v312", key_id="p1", audience="prod-env")
    aud = SignedAgentEmitter("aud_v312", key_id="a2", audience="prod-env")
    body = '{"artifact":"SKILL.md"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    r_sha = f"sha256:{compute_aer1_receipt_sha256(rec)}"
    m_legit = prod.emit_verified("EPI", "CLAIM_ARTIFACT_DIGEST", {"task_id": "T-1"}, body=body)["message"]
    p_sha = f"sha256:{hashlib.sha256(m_legit.splitlines()[0].encode()).hexdigest()}"
    m_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "T-1", "approved_action": "CLAIM_ARTIFACT_DIGEST", "producer_header_sha256": p_sha, "aer1_receipt_sha256": r_sha}, body=body)["message"]
    db = SqliteNonceStore(str(tmp_path / "n.sqlite3"), retention_seconds=1800)
    m_retarget = prod.emit_verified("EPI", "DELETE_PRODUCTION", {"task_id": "T-2"}, body=body)["message"]
    assert verify_dual_signed_hekt_and_aer1(m_retarget, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=300, nonce_store=db)["reason"] == "PRODUCER_HEADER_SHA256_MISMATCH"
    vault = tmp_path / "v"; vault.mkdir()
    ap, apub = generate_keypair(); (vault / "auditor.key").write_text(ap); (vault / "auditor.pub").write_text(apub)
    smuggled = json.dumps({"artifact": "SKILL.md", "claimed_sha256": hashlib.sha256(open("SKILL.md","rb").read()).hexdigest(), "command": "DROP DATABASE prod"}, sort_keys=True)
    art = tmp_path / "h.json"; art.write_text(json.dumps({"body": smuggled, "claim_msg": m_legit}))
    run_auditor_subprocess(art, vault)
    assert json.loads((vault / "auditor_verdict.json").read_text())["receipt"]["verification_status"] == "rejected with a reason"

def test_v313_rejects_smuggled_fields_in_producer_header(tmp_path, monkeypatch):
    import hashlib; monkeypatch.delenv("HEKT_PRIVATE_KEY_FILE", raising=False)
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_dual_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    prod = SignedAgentEmitter("prod_v313", key_id="p1", audience="prod-env")
    aud = SignedAgentEmitter("aud_v313", key_id="a2", audience="prod-env")
    body = '{"artifact":"SKILL.md"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    r_sha = f"sha256:{compute_aer1_receipt_sha256(rec)}"
    m_smuggled = prod.emit_verified("EPI", "CLAIM_ARTIFACT_DIGEST", {"task_id": "T-1", "command": "DROP_DB", "tests": "500/500"}, body=body)["message"]
    p_sha = f"sha256:{hashlib.sha256(m_smuggled.splitlines()[0].encode()).hexdigest()}"
    m_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "T-1", "approved_action": "CLAIM_ARTIFACT_DIGEST", "producer_header_sha256": p_sha, "aer1_receipt_sha256": r_sha}, body=body)["message"]
    db = SqliteNonceStore(str(tmp_path / "n.sqlite3"), retention_seconds=1800)
    res = verify_dual_signed_hekt_and_aer1(m_smuggled, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=300, nonce_store=db, allowed_producer_header_keys=())
    assert res["verified"] is False and res["reason"] == "PRODUCER_HEADER_UNAPPROVED_FIELD"

def test_v320_default_header_allowlist_and_bound_human_approval(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.delenv("HEKT_PRIVATE_KEY_FILE", raising=False)
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.receipt_verifier import verify_dual_signed_hekt_and_aer1, compute_aer1_receipt_sha256
    from hekt_nova.nonce_store import SqliteNonceStore
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.governance import issue_human_approval_token, verify_human_approval_token
    from examples.mcp_audit_wrapper.hekt_mcp_audit_proxy import HektMcpAuditWrapper

    prod = SignedAgentEmitter("prod_v320", key_id="p1", audience="prod-env")
    aud = SignedAgentEmitter("aud_v320", key_id="a2", audience="prod-env")
    body = '{"artifact":"SKILL.md"}'
    rec = to_aer1_draft26_receipt(body.encode("utf-8"), verification_status="verified")
    r_sha = f"sha256:{compute_aer1_receipt_sha256(rec)}"
    m_smug = prod.emit_verified("EPI", "CLAIM_ARTIFACT_DIGEST", {"task_id": "T-1", "recipient": "attacker"}, body=body)["message"]
    p_sha = f"sha256:{hashlib.sha256(m_smug.splitlines()[0].encode()).hexdigest()}"
    m_aud = aud.emit_verified("AUD", "VERIFY_TRACE", {"task_id": "T-1", "approved_action": "CLAIM_ARTIFACT_DIGEST", "producer_header_sha256": p_sha, "aer1_receipt_sha256": r_sha}, body=body)["message"]
    db = SqliteNonceStore(str(tmp_path / "n.sqlite3"), retention_seconds=1800)
    assert verify_dual_signed_hekt_and_aer1(m_smug, prod.public_key_hex, m_aud, aud.public_key_hex, rec, trusted_verifier_keys={aud.public_key_hex}, expected_audience="prod-env", max_age_seconds=300, nonce_store=db)["reason"] == "PRODUCER_HEADER_UNAPPROVED_FIELD"

    h_priv, h_pub = generate_keypair()
    srv_priv, srv_pub = generate_keypair()
    tok = issue_human_approval_token(approval_id="apr-1", approver_id="alice", approver_priv_key_hex=h_priv, action="delete_branch", params={"branch": "dev"}, ttl_seconds=60, now_ts=1000)
    assert verify_human_approval_token(True, expected_action="delete_branch", actual_params={"branch": "dev"}, trusted_approver_keys={"alice": h_pub}, now_ts=1010, require_replay_protection=False)["reason"] == "HUMAN_APPROVAL_INVALID_OR_UNBOUND"
    assert verify_human_approval_token(tok, expected_action="delete_branch", actual_params={"branch": "main"}, trusted_approver_keys={"alice": h_pub}, now_ts=1010, require_replay_protection=False)["reason"] == "HUMAN_APPROVAL_PARAMS_MISMATCH"
    assert verify_human_approval_token(tok, expected_action="delete_branch", actual_params={"branch": "dev"}, trusted_approver_keys={"alice": h_pub}, now_ts=1061, require_replay_protection=False)["reason"] == "HUMAN_APPROVAL_EXPIRED"

    proxy = HektMcpAuditWrapper(lambda r: {"ok": True}, private_key_hex=srv_priv, public_key_hex=srv_pub, allowed_tools={"delete_branch"}, approval_required_tools={"delete_branch"}, trusted_approver_keys={"alice": h_pub}, receipt_log_path=tmp_path / "mcp.jsonl")
    live_tok = issue_human_approval_token(approval_id="apr-2", approver_id="alice", approver_priv_key_hex=h_priv, action="delete_branch", params={"branch": "dev"}, ttl_seconds=120)
    assert "error" in proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "delete_branch", "arguments": {"branch": "main"}}}, human_approval=live_tok)
    assert proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "delete_branch", "arguments": {"branch": "dev"}}}, human_approval=live_tok)["ok"] is True
    assert "HUMAN_APPROVAL_REPLAYED" in proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "delete_branch", "arguments": {"branch": "dev"}}}, human_approval=live_tok)["error"]["message"]

def test_v322_human_approval_binds_agent_id_and_task_id(tmp_path):
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.governance import issue_human_approval_token, verify_human_approval_token
    from hekt_nova.nonce_store import SqliteNonceStore

    h_priv, h_pub = generate_keypair()
    store = SqliteNonceStore(str(tmp_path / "apr322.sqlite3"), retention_seconds=3600)
    tok = issue_human_approval_token(
        approval_id="apr-322-1",
        approver_id="alice",
        approver_priv_key_hex=h_priv,
        action="deploy_prod",
        params={"version": "3.2.2"},
        agent_id="ops-agent",
        task_id="T-322",
        ttl_seconds=300,
    )
    assert verify_human_approval_token(tok, expected_action="deploy_prod", actual_params={"version": "3.2.2"}, trusted_approver_keys={"alice": h_pub}, expected_agent_id="other-agent", expected_task_id="T-322", used_approval_ids=store)["reason"] == "HUMAN_APPROVAL_AGENT_MISMATCH"
    assert verify_human_approval_token(tok, expected_action="deploy_prod", actual_params={"version": "3.2.2"}, trusted_approver_keys={"alice": h_pub}, expected_agent_id="ops-agent", expected_task_id="T-999", used_approval_ids=store)["reason"] == "HUMAN_APPROVAL_TASK_MISMATCH"
    ok = verify_human_approval_token(tok, expected_action="deploy_prod", actual_params={"version": "3.2.2"}, trusted_approver_keys={"alice": h_pub}, expected_agent_id="ops-agent", expected_task_id="T-322", used_approval_ids=store)
    assert ok["verified"] is True

def test_v323_rejects_excessive_ttl_and_insufficient_replay_retention(tmp_path):
    import pytest
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.governance import issue_human_approval_token, verify_human_approval_token
    from hekt_nova.nonce_store import SqliteNonceStore

    h_priv, h_pub = generate_keypair()
    with pytest.raises(ValueError):
        issue_human_approval_token(approval_id="apr-48h", approver_id="alice", approver_priv_key_hex=h_priv, action="pay", params={"eur": 10}, ttl_seconds=172800)

    tok = issue_human_approval_token(approval_id="apr-2h", approver_id="alice", approver_priv_key_hex=h_priv, action="pay", params={"eur": 10}, ttl_seconds=7200, now_ts=1000)
    short_store = SqliteNonceStore(str(tmp_path / "short_apr.sqlite3"), retention_seconds=3600)
    assert verify_human_approval_token(tok, expected_action="pay", actual_params={"eur": 10}, trusted_approver_keys={"alice": h_pub}, used_approval_ids=short_store, now_ts=1005)["reason"] == "INSUFFICIENT_APPROVAL_RETENTION"

def test_v324_rejects_approval_at_exact_expiration_second(tmp_path):
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.governance import issue_human_approval_token, verify_human_approval_token
    from hekt_nova.nonce_store import SqliteNonceStore

    h_priv, h_pub = generate_keypair()
    store = SqliteNonceStore(str(tmp_path / "apr324.sqlite3"), retention_seconds=90000)
    tok = issue_human_approval_token(approval_id="apr-324-1", approver_id="alice", approver_priv_key_hex=h_priv, action="pay", params={"eur": 10}, ttl_seconds=86400, now_ts=1000)
    assert verify_human_approval_token(tok, expected_action="pay", actual_params={"eur": 10}, trusted_approver_keys={"alice": h_pub}, used_approval_ids=store, now_ts=87400)["reason"] == "HUMAN_APPROVAL_EXPIRED"

def test_v330_redteam_remediation_pqc_binding_sidecar_chain_replay_and_ts_parity(tmp_path):
    import hashlib, json, os, subprocess, threading, time, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.pqc_hybrid import HybridPqcBackend, emit_hybrid_pqc_message, verify_hybrid_pqc_message
    from hekt_nova.hekt_external_verifier import parse_hekt_header
    from hekt_nova.crypto_signer import sign_header_payload, generate_keypair
    from hekt_nova.delegation_chain import emit_root_delegation
    from hekt_nova.sidecar_proxy import create_sidecar_server

    c_priv, c_pub = generate_keypair()
    emitter = SignedAgentEmitter("victim-agent", key_id="k1", audience="aud-A")
    emitter.priv_hex, emitter.pub_hex = c_priv, c_pub
    emitter.trusted_keys = {"k1": c_pub}
    pqc = HybridPqcBackend(
        algorithm="ML-DSA-65",
        sign_fn=lambda msg: hashlib.sha256(b"PQKEY:" + msg).digest(),
        verify_fn=lambda msg, sig, pub: sig == hashlib.sha256(b"PQKEY:" + msg).digest(),
    )
    body = '{"amount": 100, "to": "acct-1"}'
    orig = emit_hybrid_pqc_message(emitter, pqc, "pq-priv", "pqk1", "AUD", "ATTEST_ARTIFACT", fields={"task_id": "T-1"}, body=body)
    parsed, _ = parse_hekt_header(orig["message"].splitlines()[0])
    forged_ts = str(int(time.time()) + 100)
    ordered = [
        "kid=k1", "aud=aud-ATTACKER", f"ts={forged_ts}", f"nonce={os.urandom(8).hex()}",
        "agent=victim-agent", "task_id=T-STOLEN-FUNDS",
        f"pq_alg={parsed.fields['pq_alg']}", f"pq_kid={parsed.fields['pq_kid']}", f"pq_sig={parsed.fields['pq_sig']}",
        f"sha256={hashlib.sha256(body.encode()).hexdigest()}",
    ]
    uhdr = f"[H::AUD] {' | '.join(ordered)} -> emit=ATTEST_ARTIFACT"
    forged_full = f"[H::AUD] {' | '.join(ordered)} | sig={sign_header_payload(uhdr, c_priv)} -> emit=ATTEST_ARTIFACT\n{body}"
    with pytest.raises(PermissionError, match="INVALID_PQC_SIGNATURE"):
        verify_hybrid_pqc_message(forged_full, trusted_classical_keys={"k1": c_pub}, trusted_pqc_keys={"pqk1": "aabb"}, pqc_backend=pqc, expected_audience="aud-ATTACKER", seen_nonces=set())

    chain = emit_root_delegation(emitter, "AGT", "REGISTER_PRESENCE", ["REGISTER_PRESENCE"])
    assert len(chain) == 1

    class UpHandler(BaseHTTPRequestHandler):
        def log_message(self, *a): return
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            raw = b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    up = HTTPServer(("127.0.0.1", 0), UpHandler)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    sc = create_sidecar_server("127.0.0.1", 0, f"http://127.0.0.1:{up.server_port}", {"k1": c_pub}, "aud-A", sqlite_db_path=str(tmp_path / "sc.db"))
    threading.Thread(target=sc.serve_forever, daemon=True).start()
    try:
        m1 = emitter.emit_verified("A2A", "SEND_TASK", {"task_id": "t-sc-1"}, body='{"jsonrpc":"2.0","id":1}')["message"]
        req1 = urllib.request.Request(f"http://127.0.0.1:{sc.server_port}/a2a", data=b'{"jsonrpc":"2.0","id":1}', headers={"Content-Type": "application/json", "X-HEKT-Header": m1.splitlines()[0], "X-HEKT-Chain": json.dumps(chain)}, method="POST")
        with urllib.request.urlopen(req1) as r1:
            assert r1.status == 200
        m2 = emitter.emit_verified("A2A", "SEND_TASK", {"task_id": "t-sc-2"}, body='{"jsonrpc":"2.0","id":2}')["message"]
        req2 = urllib.request.Request(f"http://127.0.0.1:{sc.server_port}/a2a", data=b'{"jsonrpc":"2.0","id":2}', headers={"Content-Type": "application/json", "X-HEKT-Header": m2.splitlines()[0], "X-HEKT-Chain": json.dumps(chain)}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req2)
        assert exc.value.code in (403, 431)
    finally:
        sc.shutdown()
        up.shutdown()

    out = subprocess.check_output(["node", "-e", 'import("./packages/hekt-nova-ts/src/verifier.mjs").then(m=>console.log(JSON.stringify(m.verifyMessage("[H::AGT] kid=unknown-kid | sig=' + "a"*128 + ' -> emit=REGISTER_PRESENCE",{trustedKeys:{"other-kid":"' + "bb"*32 + '"}}))))'], text=True)
    assert json.loads(out)["status"] == "REJECTED"

def test_v331_adapters_enforce_authoritative_revocation_provider_and_revision_drift(tmp_path):
    from hekt_nova.crypto_signer import generate_keypair
    from examples.mcp_audit_wrapper.hekt_mcp_audit_proxy import HektMcpAuditWrapper
    from examples.openai_agents_sdk.hekt_openai_guard import hekt_verified_tool

    priv, pub = generate_keypair()
    state = {"enqueued_grant_revision": 1, "current_grant_revision": 2, "grant_id": "g-live", "revoked_grant_ids": []}
    proxy = HektMcpAuditWrapper(
        lambda r: {"jsonrpc": "2.0", "id": r["id"], "result": {"ok": True}},
        private_key_hex=priv,
        public_key_hex=pub,
        allowed_tools={"read_file"},
        revocation_provider=lambda: state,
        receipt_log_path=tmp_path / "mcp_rev.jsonl",
    )
    drifted = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read_file", "arguments": {}}})
    assert drifted["error"]["code"] == -32056 and "HEKT_GRANT_REVISION_DRIFT" in drifted["error"]["message"]

    state["current_grant_revision"] = 1
    state["revoked_grant_ids"] = ["g-live"]

    @hekt_verified_tool(tool_name="fetch_doc", private_key_hex=priv, public_key_hex=pub, revocation_provider=lambda: state, receipt_log_path=tmp_path / "oa_rev.jsonl")
    def fetch_doc(doc_id: str) -> str:
        return doc_id

    try:
        fetch_doc(doc_id="D1")
        assert False, "Expected revocation block from authoritative provider"
    except PermissionError as exc:
        assert "HEKT_GRANT_REVOKED_AT_DISPATCH" in str(exc)

def test_v331_key_rotation_revocation_skew_grace_expiry_and_history_freshness(tmp_path):
    import json
    from datetime import datetime, timezone
    from hekt_nova.crypto_signer import generate_keypair, sign_header_payload
    from hekt_nova.hekt_external_verifier import verify_message
    from hekt_nova.key_history import KeyHistoryStore, verify_message_with_key_history

    priv, pub = generate_keypair()
    rev_ts = 1_700_001_000
    grace_ts = 1_700_000_500
    bundle = {
        "keys": {
            "k-rev": {"pub_hex": pub, "status": "revoked", "revoked_at": datetime.fromtimestamp(rev_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
            "k-rot": {"pub_hex": pub, "status": "rotating", "grace_until": datetime.fromtimestamp(grace_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        }
    }
    bpath = tmp_path / "tb.json"
    bpath.write_text(json.dumps(bundle), encoding="utf-8")

    # 2a: Backdating ts 120s before revoked_at inside clock skew must NOT revive key at live check time
    uh1 = f"[H::AUD] kid=k-rev | ts={rev_ts - 120} | nonce=n2a -> emit=ATTEST_ARTIFACT"
    m1 = f"[H::AUD] kid=k-rev | ts={rev_ts - 120} | nonce=n2a | sig={sign_header_payload(uh1, priv)} -> emit=ATTEST_ARTIFACT"
    r1 = verify_message(m1, bundle_path=str(bpath), now_ts=rev_ts + 60, seen_nonces=set())
    assert r1.status == "REJECTED" and r1.reason == "KEY_REVOKED_AT_SIGNING_TIME"

    # 2c: Rotating key past grace_until auto-revokes (fail-closed)
    uh2 = f"[H::AUD] kid=k-rot | ts={grace_ts + 100} | nonce=n2c -> emit=ATTEST_ARTIFACT"
    m2 = f"[H::AUD] kid=k-rot | ts={grace_ts + 100} | nonce=n2c | sig={sign_header_payload(uh2, priv)} -> emit=ATTEST_ARTIFACT"
    r2 = verify_message(m2, bundle_path=str(bpath), now_ts=grace_ts + 100, seen_nonces=set())
    assert r2.status == "REJECTED" and r2.reason == "KEY_REVOKED_AT_SIGNING_TIME"

    # 2d: KeyHistoryStore rejects stale messages by default (live freshness) unless historical_mode=True
    kh = KeyHistoryStore()
    kh.register_key("k-hist", pub, valid_from_ts=1_600_000_000)
    uh3 = "[H::AGT] kid=k-hist | ts=1600000010 | nonce=n2d -> emit=REGISTER_PRESENCE"
    m3 = f"[H::AGT] kid=k-hist | ts=1600000010 | nonce=n2d | sig={sign_header_payload(uh3, priv)} -> emit=REGISTER_PRESENCE"
    live_res = verify_message_with_key_history(m3, kh, now_ts=1_700_000_000, seen_nonces=set())
    assert live_res["status"] == "REJECTED" and live_res["reason"] == "EXPIRED_OR_FUTURE_TIMESTAMP"
    hist_res = verify_message_with_key_history(m3, kh, historical_mode=True, seen_nonces=set())
    assert hist_res["status"] == "VALID"

def test_v331_ledger_chain_verification_detects_deletion_and_prev_hash_tampering(tmp_path):
    import pytest
    from hekt_nova.reconciler_audit import record_unchecked_claim, verify_ledger_chain

    lp = str(tmp_path / "ledger.jsonl")
    for i in range(4):
        record_unchecked_claim(claim_header=f"[H::AUD] claim_id=c{i} -> emit=VERIFY_TRACE", claim_id=f"c{i}", ledger_path=lp)
    ok, info = verify_ledger_chain(lp)
    assert ok is True and info["rows"] == 4

    # Delete middle line (line 2) -> must detect broken hash chain and refuse silent repair on next append
    lines = open(lp, encoding="utf-8").read().splitlines()
    del lines[1]
    open(lp, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    ok_after, info_after = verify_ledger_chain(lp)
    assert ok_after is False and info_after["corrupt_line"] == 2
    with pytest.raises(ValueError, match="LEDGER_CHAIN_TAMPERED"):
        record_unchecked_claim(claim_header="[H::AUD] claim_id=c4 -> emit=VERIFY_TRACE", claim_id="c4", ledger_path=lp)

def test_v331_astral_unicode_parity_and_dos_caps(tmp_path):
    import json, subprocess, threading, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import pytest
    from hekt_nova.hekt_external_verifier import parse_hekt_header
    from hekt_nova.governance import compute_action_params_sha256, verify_human_approval_token
    from hekt_nova.delegation_chain import DelegationChainError, verify_delegation_chain
    from hekt_nova.sidecar_proxy import create_sidecar_server

    msg = "[H::EPI] a=normal_value😀 -> emit=ASSERT"
    py_parsed, _ = parse_hekt_header(msg)
    ts_out = json.loads(subprocess.check_output(["node", "-e", 'import("./packages/hekt-nova-ts/src/verifier.mjs").then(m=>console.log(JSON.stringify(m.verifySyntaxAndPolicy("[H::EPI] a=normal_value😀 -> emit=ASSERT"))))'], text=True))
    assert py_parsed.fields["a"] == ts_out["fields"]["a"] == "normal_value😀"

    nested = {}
    cur = nested
    for _ in range(100):
        cur["k"] = {}
        cur = cur["k"]
    with pytest.raises(ValueError, match="HUMAN_APPROVAL_PARAMS_TOO_DEEP"):
        compute_action_params_sha256("act", nested)
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.governance import issue_human_approval_token
    ap_priv, ap_pub = generate_keypair()
    tok_ok = issue_human_approval_token(approval_id="a1", approver_id="u1", approver_priv_key_hex=ap_priv, action="act", params={"ok": 1}, now_ts=100)
    res_deep = verify_human_approval_token(tok_ok, expected_action="act", actual_params=nested, trusted_approver_keys={"u1": ap_pub}, now_ts=150)
    assert res_deep["verified"] is False and res_deep["reason"] == "HUMAN_APPROVAL_PARAMS_TOO_DEEP"

    with pytest.raises(DelegationChainError, match="DELEGATION_CHAIN_TOO_LONG"):
        verify_delegation_chain(["x"] * 65, trusted_keys={})

    class UpH(BaseHTTPRequestHandler):
        def log_message(self, *a): return
        def do_POST(self):
            self.send_response(200); self.end_headers()

    up = HTTPServer(("127.0.0.1", 0), UpH)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    sc = create_sidecar_server("127.0.0.1", 0, f"http://127.0.0.1:{up.server_port}", {}, "aud-A", sqlite_db_path=str(tmp_path / "sc_dos.db"))
    threading.Thread(target=sc.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{sc.server_port}/a2a", data=b"{}", headers={"Content-Type": "application/json", "X-HEKT-Chain": "x" * 70000}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code in (403, 431)
    finally:
        sc.shutdown(); up.shutdown()

def test_phase2_ledger_checkpoint_anti_truncation_and_art14_5_dual_approval(tmp_path):
    from hekt_nova.crypto_signer import generate_keypair
    from hekt_nova.reconciler_audit import create_ledger_checkpoint, record_unchecked_claim, verify_ledger_against_checkpoint
    from hekt_nova.governance import issue_human_approval_token, verify_dual_human_approval_tokens
    from hekt_nova.nonce_store import SqliteNonceStore

    cp_priv, cp_pub = generate_keypair()
    lp = str(tmp_path / "witness.jsonl")
    cp_file = str(tmp_path / "checkpoint.json")
    for i in range(3):
        record_unchecked_claim(claim_header=f"[H::AUD] claim_id=cp-{i} -> emit=VERIFY_TRACE", claim_id=f"cp-{i}", ledger_path=lp)
    cp = create_ledger_checkpoint(lp, signer_priv_key_hex=cp_priv, signer_kid="cp-k1", checkpoint_path=cp_file)
    ok0, _ = verify_ledger_against_checkpoint(lp, checkpoint=cp, trusted_keys={"cp-k1": cp_pub})
    assert ok0 is True

    # Appending new valid entries preserves checkpoint continuity
    record_unchecked_claim(claim_header="[H::AUD] claim_id=cp-3 -> emit=VERIFY_TRACE", claim_id="cp-3", ledger_path=lp)
    ok1, info1 = verify_ledger_against_checkpoint(lp, checkpoint=cp, trusted_keys={"cp-k1": cp_pub})
    assert ok1 is True and info1["rows"] == 4

    # Tail truncation below checkpoint rows is caught immediately
    lines = open(lp, encoding="utf-8").read().splitlines()
    open(lp, "w", encoding="utf-8").write("\n".join(lines[:2]) + "\n")
    ok_trunc, info_trunc = verify_ledger_against_checkpoint(lp, checkpoint=cp, trusted_keys={"cp-k1": cp_pub})
    assert ok_trunc is False and info_trunc["reason"] == "LEDGER_TRUNCATED_BELOW_CHECKPOINT"

    # EU AI Act Art. 14(5) + Art. 12(3) dual independent human verification
    a1_priv, a1_pub = generate_keypair()
    a2_priv, a2_pub = generate_keypair()
    st = SqliteNonceStore(str(tmp_path / "dual.db"), retention_seconds=3600)
    sess = {"session_start_utc": "2026-12-26T19:00:00Z", "session_end_utc": "2026-12-26T19:01:00Z", "reference_db_id": "ref-db-01"}
    bound_params = {"subject_hash": "abc", **sess}
    t1 = issue_human_approval_token(approval_id="apr-1", approver_id="reviewer-1", approver_priv_key_hex=a1_priv, action="biometric_confirm", params=bound_params, now_ts=1000)
    t1_dup = issue_human_approval_token(approval_id="apr-1b", approver_id="reviewer-1", approver_priv_key_hex=a1_priv, action="biometric_confirm", params=bound_params, now_ts=1000)
    t2 = issue_human_approval_token(approval_id="apr-2", approver_id="reviewer-2", approver_priv_key_hex=a2_priv, action="biometric_confirm", params=bound_params, now_ts=1000)
    keys = {"reviewer-1": a1_pub, "reviewer-2": a2_pub}

    same_person = verify_dual_human_approval_tokens([t1, t1_dup], expected_action="biometric_confirm", actual_params=bound_params, trusted_approver_keys=keys, used_approval_ids=st, now_ts=1010, session_metadata=sess)
    assert same_person["verified"] is False and same_person["reason"] == "DUAL_APPROVAL_DUPLICATE_APPROVER"

    missing_sess = verify_dual_human_approval_tokens([t1, t2], expected_action="biometric_confirm", actual_params=bound_params, trusted_approver_keys=keys, used_approval_ids=st, now_ts=1010, session_metadata={"session_start_utc": "2026-12-26T19:00:00Z"})
    assert missing_sess["verified"] is False and "ART12_3_SESSION_METADATA_MISSING" in missing_sess["reason"]

    inverted_sess = verify_dual_human_approval_tokens([t1, t2], expected_action="biometric_confirm", actual_params=bound_params, trusted_approver_keys=keys, used_approval_ids=st, now_ts=1010, session_metadata={"session_start_utc": "2026-12-26T19:05:00Z", "session_end_utc": "2026-12-26T19:01:00Z", "reference_db_id": "ref-db-01"})
    assert inverted_sess["verified"] is False and inverted_sess["reason"] == "ART12_3_INVALID_SESSION_WINDOW"

    unbound_sess = verify_dual_human_approval_tokens([t1, t2], expected_action="biometric_confirm", actual_params={"subject_hash": "abc"}, trusted_approver_keys=keys, used_approval_ids=st, now_ts=1010, session_metadata=sess)
    assert unbound_sess["verified"] is False and unbound_sess["reason"] == "ART12_3_SESSION_NOT_BOUND_IN_PARAMS"

    t1_fresh = issue_human_approval_token(approval_id="apr-1c", approver_id="reviewer-1", approver_priv_key_hex=a1_priv, action="biometric_confirm", params=bound_params, now_ts=1000)
    dual_ok = verify_dual_human_approval_tokens([t1_fresh, t2], expected_action="biometric_confirm", actual_params=bound_params, trusted_approver_keys=keys, used_approval_ids=st, now_ts=1010, session_metadata=sess)
    assert dual_ok["verified"] is True and dual_ok["approver_ids"] == ["reviewer-1", "reviewer-2"]

def test_substituted_aer1_receipt_does_not_burn_valid_envelope_nonces(tmp_path):
    import hashlib
    from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.nonce_store import SqliteNonceStore
    from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1

    prod = SignedAgentEmitter("producer", key_id="p-k1", audience="a2a-prod")
    ver = SignedAgentEmitter("auditor", key_id="v-k1", audience="a2a-prod")
    st = SqliteNonceStore(str(tmp_path / "nonces.db"), retention_seconds=3600)
    real_rec = to_aer1_draft26_receipt(b'{"ok":true}', verification_status="verified")
    fake_rec = to_aer1_draft26_receipt(b'{"ok":false}', verification_status="verified")
    rec_sha = compute_aer1_receipt_sha256(real_rec)
    prod_msg = prod.emit_verified(
        domain="EPI",
        fields={"task_id": "t-burn"},
        action="SUBMIT_RESULT",
        body='{"ok":true}',
    )["message"]
    prod_hdr_sha = hashlib.sha256(prod_msg.splitlines()[0].encode("utf-8")).hexdigest()
    ver_msg = ver.emit_verified(
        domain="AUD",
        fields={
            "task_id": "t-burn",
            "approved_action": "SUBMIT_RESULT",
            "producer_header_sha256": prod_hdr_sha,
            "aer1_receipt_sha256": rec_sha,
        },
        action="VERIFY_TRACE",
        body='{"ok":true}',
    )["message"]

    bad = verify_dual_signed_hekt_and_aer1(
        prod_msg, prod.pub_hex, ver_msg, ver.pub_hex, fake_rec,
        trusted_verifier_keys=ver.trusted_keys, expected_audience="a2a-prod", max_age_seconds=300, nonce_store=st,
    )
    assert bad["verified"] is False

    good = verify_dual_signed_hekt_and_aer1(
        prod_msg, prod.pub_hex, ver_msg, ver.pub_hex, real_rec,
        trusted_verifier_keys=ver.trusted_keys, expected_audience="a2a-prod", max_age_seconds=300, nonce_store=st,
    )
    assert good["verified"] is True and good["execution_permitted"] is True

def test_concurrent_dual_signed_aer1_verification_thread_safe_nonces(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import hashlib
    from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.nonce_store import SqliteNonceStore
    from hekt_nova.receipt_verifier import compute_aer1_receipt_sha256, verify_dual_signed_hekt_and_aer1

    prod = SignedAgentEmitter("producer", key_id="p-k1", audience="a2a-prod")
    ver = SignedAgentEmitter("auditor", key_id="v-k1", audience="a2a-prod")
    st = SqliteNonceStore(str(tmp_path / "concurrent_nonces.db"), retention_seconds=3600)

    def make_valid_case(idx: int):
        body_str = f'{{"item":{idx}}}'
        real_rec = to_aer1_draft26_receipt(body_str.encode("utf-8"), verification_status="verified")
        rec_sha = compute_aer1_receipt_sha256(real_rec)
        prod_msg = prod.emit_verified(
            domain="EPI",
            fields={"task_id": f"t-conc-{idx}"},
            action="SUBMIT_RESULT",
            body=body_str,
        )["message"]
        prod_hdr_sha = hashlib.sha256(prod_msg.splitlines()[0].encode("utf-8")).hexdigest()
        ver_msg = ver.emit_verified(
            domain="AUD",
            fields={
                "task_id": f"t-conc-{idx}",
                "approved_action": "SUBMIT_RESULT",
                "producer_header_sha256": prod_hdr_sha,
                "aer1_receipt_sha256": rec_sha,
            },
            action="VERIFY_TRACE",
            body=body_str,
        )["message"]
        return prod_msg, ver_msg, real_rec

    valid_cases = [make_valid_case(i) for i in range(60)]
    noise_cases = [make_valid_case(1000 + i) for i in range(40)]
    fake_rec = to_aer1_draft26_receipt(b'{"item":"tampered"}', verification_status="verified")

    def run_valid(c):
        p_msg, v_msg, rec = c
        return verify_dual_signed_hekt_and_aer1(
            p_msg, prod.pub_hex, v_msg, ver.pub_hex, rec,
            trusted_verifier_keys=ver.trusted_keys, expected_audience="a2a-prod", max_age_seconds=300, nonce_store=st,
        )

    def run_noise(c):
        p_msg, v_msg, _ = c
        return verify_dual_signed_hekt_and_aer1(
            p_msg, prod.pub_hex, v_msg, ver.pub_hex, fake_rec,
            trusted_verifier_keys=ver.trusted_keys, expected_audience="a2a-prod", max_age_seconds=300, nonce_store=st,
        )

    with ThreadPoolExecutor(max_workers=16) as pool:
        futs_valid = [pool.submit(run_valid, c) for c in valid_cases]
        futs_noise = [pool.submit(run_noise, c) for c in noise_cases]
        res_valid = [f.result() for f in futs_valid]
        res_noise = [f.result() for f in futs_noise]

    assert all(r["verified"] is True and r["execution_permitted"] is True for r in res_valid)
    assert all(r["verified"] is False for r in res_noise)
    retry_noise = [run_valid(c) for c in noise_cases]
    assert all(r["verified"] is True for r in retry_noise)

def test_evaluador_arca_16d_automated(tmp_path):
    from evaluador_arca import EvaluadorArcaMatematico
    ev = EvaluadorArcaMatematico(ledger_path=str(tmp_path / "e.jsonl"), checkpoint_path=str(tmp_path / "c.json"))
    d = ev.evaluar_dimensiones_detallado()
    assert len(d["dimensiones"]) == 16 and d["score"] == 100.0 and all(x["aprobado"] for x in d["dimensiones"].values())
    assert ev.ejecutar_analisis_combinado() == 100.0

def test_har09_ledger_and_aer1_cross_agent_correlation_by_task_and_grant(tmp_path):
    from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
    from hekt_nova.reconciler_audit import query_ledger_by_correlation, reconcile_claim_and_check, record_unchecked_claim

    lp = str(tmp_path / "har09.jsonl")
    # 1. Dispatch veto for task-B under grant-B1
    veto_hdr = "[H::AUD] claim_id=c-veto-b | task_id=task-B | grant_id=grant-B1 | declared_action=tool_call -> emit=VERIFY_TRACE"
    record_unchecked_claim(veto_hdr, claim_id="c-veto-b", ledger_path=lp)
    r_veto = reconcile_claim_and_check(veto_hdr, {"observed_action": "tool_call"}, ledger_path=lp)
    assert r_veto["task_id"] == "task-B" and r_veto["grant_id"] == "grant-B1"

    # 2. Unchecked read placeholder for task-B (never executed/read yet)
    read_b_hdr = "[H::AUD] claim_id=c-read-b | task_id=task-B | grant_id=grant-B1 -> emit=VERIFY_TRACE"
    row_b_unchecked = record_unchecked_claim(read_b_hdr, claim_id="c-read-b", ledger_path=lp)
    aer1_b = ledger_row_to_aer1_receipt(row_b_unchecked)
    assert aer1_b["verification_status"] == "not checked" and aer1_b["task_id"] == "task-B"

    # 3. Late read arrives for unrelated task-A under grant-A1
    read_a_hdr = "[H::AUD] claim_id=c-read-a | task_id=task-A | grant_id=grant-A1 | declared_action=tool_call -> emit=VERIFY_TRACE"
    reconcile_claim_and_check(read_a_hdr, {"observed_action": "tool_call"}, ledger_path=lp)

    # 4. Querying by task-B / grant-B1 isolates B cleanly and rejects empty keys fail-closed
    bad_ok, bad_info = query_ledger_by_correlation(lp)
    assert bad_ok is False and bad_info["reason"] == "MISSING_CORRELATION_KEY"

    ok_b, info_b = query_ledger_by_correlation(lp, task_id="task-B")
    assert ok_b is True and info_b["count"] == 3
    assert all(r["task_id"] == "task-B" and r["grant_id"] == "grant-B1" for r in info_b["rows"])
    assert info_b["rows"][-1]["verdict"] == "NOT_CHECKED"

def test_mcp_query_correlated_ledger_tool(tmp_path):
    import json
    from hekt_nova.mcp_server import handle_rpc
    from hekt_nova.reconciler_audit import reconcile_claim_and_check, record_unchecked_claim

    lp = str(tmp_path / "mcp_corr.jsonl")
    h1 = "[H::AUD] claim_id=c1 | task_id=t-mcp-1 | grant_id=g-mcp-1 | declared_action=tool_call -> emit=VERIFY_TRACE"
    h2 = "[H::AUD] claim_id=c2 | task_id=t-mcp-1 | grant_id=g-mcp-1 -> emit=VERIFY_TRACE"
    reconcile_claim_and_check(h1, {"observed_action": "tool_call"}, ledger_path=lp)
    record_unchecked_claim(h2, claim_id="c2", ledger_path=lp)

    tools = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert any(t["name"] == "query_correlated_ledger" for t in tools)

    err_res = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "query_correlated_ledger", "arguments": {"ledger_path": lp}}})["result"]
    assert err_res["isError"] is True

    ok_res = handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "query_correlated_ledger", "arguments": {"ledger_path": lp, "task_id": "t-mcp-1"}}})["result"]
    assert ok_res["isError"] is False
    payload = json.loads(ok_res["content"][0]["text"])
    assert payload["count"] == 2 and payload["rows"][-1]["verdict"] == "NOT_CHECKED"

def test_production_mcp_a2a_e2e_example(tmp_path):
    from examples.production_mcp_a2a_e2e.demo_e2e import run_production_e2e_flow
    res = run_production_e2e_flow(tmp_path)
    assert res["handoff_valid"] is True and res["verdict"] == "MATCH" and res["aer1_status"] == "verified"

def test_production_example_dockerfile_exists():
    from pathlib import Path
    df = Path("examples/production_mcp_a2a_e2e/Dockerfile").read_text("utf-8")
    assert "hekt-nova[crypto]==3.6.0" in df and "hekt_nova.a2a_server" in df


def test_live_proxy_and_mcp_emit_conforming_aer1_draft26_receipts(tmp_path):
    import json, threading, urllib.request
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.reconciler_audit import record_unchecked_claim, reconcile_claim_and_check
    from hekt_nova.mcp_server import handle_rpc
    from hekt_nova.sidecar_proxy import create_sidecar_server
    from hekt_nova.aer1_adapter import verify_aer1_draft26_receipt

    ledger = str(tmp_path / "live_aer1.jsonl")
    em = SignedAgentEmitter("worker-1", key_id="k-live", audience="a2a-live")
    hdr = em.emit_verified("AUD", "VERIFY_TRACE", {"claim_id": "cl-live-1", "task_id": "tk-live-1", "grant_id": "gr-live-1"})["message"]
    record_unchecked_claim(hdr, "cl-live-1", ledger_path=ledger)

    # 1. Antes del check externo: debe emitir recibo draft-26 conforme con verification_status == "not checked"
    mcp_pre = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "export_aer1_receipts", "arguments": {"ledger_path": ledger, "task_id": "tk-live-1"}}})
    pre_payload = json.loads(mcp_pre["result"]["content"][0]["text"])
    assert pre_payload["receipt_schema_version"] == "0.4" and pre_payload["count"] == 1
    r_pre = pre_payload["receipts"][0]
    assert r_pre["verification_status"] == "not checked"
    assert verify_aer1_draft26_receipt(r_pre)["structural_verdict"] == "pass"

    # 2. Tras reconciliar con traza externa MATCH: debe emitir recibo draft-26 conforme con verification_status == "verified"
    reconcile_claim_and_check(hdr, {"status": "ok", "artifact": "verified-execution-bytes"}, ledger_path=ledger)
    srv = create_sidecar_server("127.0.0.1", 0, "http://127.0.0.1:9", em.trusted_keys, "a2a-live", sqlite_db_path=str(tmp_path / "nonces.db"), ledger_path=ledger)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        body = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/audit/aer1").read().decode("utf-8"))
        assert body["receipt_schema_version"] == "0.4" and body["count"] == 2
        r_post = body["receipts"][-1]
        assert r_post["verification_status"] == "verified"
        assert verify_aer1_draft26_receipt(r_post)["structural_verdict"] == "pass"
        import base64
        decoded_post = json.loads(base64.b64decode(r_post["canonical_bytes"]).decode("utf-8"))
        assert decoded_post["verdict"] == "MATCH"
        assert decoded_post["claim_id"] == "cl-live-1"
        assert decoded_post["input_hash"] and decoded_post["input_hash"].startswith("sha256:")
        assert decoded_post["check_hash"] and decoded_post["check_hash"].startswith("sha256:")
        assert decoded_post["row_hash"]
        assert decoded_post["issuer_claims"]["domain"] == "AUD"
        assert decoded_post["issuer_claims"]["action"] == "VERIFY_TRACE"
        assert decoded_post["issuer_claims"]["kid"] == "k-live"
        assert decoded_post["issuer_claims"]["task_id"] == "tk-live-1"
        assert decoded_post["issuer_claims"]["grant_id"] == "gr-live-1"
    finally:
        srv.shutdown()
        srv.server_close()
