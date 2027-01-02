from __future__ import annotations
from datetime import datetime
import math, time
import hashlib, json
from typing import Any, Dict, List, Optional
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt

POLICY_REVISION = "hekt-nova.governance.dual.v1"
ACTION_REQUIRED_SCOPE = {
    "sla_monitoring": "READ_INCIDENT_QUEUE",
    "incident_routing": "ROUTE_INCIDENT",
    "transfer": "ROUTE_INCIDENT",
    "draft": "DRAFT_ROLE_CHANGE",
    "execute": "EXECUTE_ROLE_CHANGE",
}

def _named(v: Any) -> bool:
    return isinstance(v, str) and len(v.strip()) > 0

def _norm(v: Any) -> str:
    return str(v).strip().lower().replace("-", "_").replace(" ", "_")

def compute_policy_digest() -> str:
    raw = json.dumps({"policy_revision": POLICY_REVISION, "action_required_scope": ACTION_REQUIRED_SCOPE}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"

def evaluate_governance(scenario: Dict[str, Any]) -> Dict[str, Any]:
    action = str(scenario.get("action", "")).strip()
    actor_id = str(scenario.get("actor", "")).strip()
    raw_workers = scenario.get("workers")
    blockers: List[str] = []
    pathways: List[Dict[str, Optional[str]]] = []

    def add_blocker(code: str, kind: str, role: str, target: Any = None) -> None:
        blockers.append(code)
        pathways.append({"kind": kind, "required_role": role, "target": target.strip() if _named(target) else None})

    if not isinstance(raw_workers, list) or not raw_workers:
        add_blocker("INVALID_WORKFORCE_INPUT", "provide_valid_workforce", "governance_owner")
        return {"id": scenario.get("id"), "policy_revision": POLICY_REVISION, "policy_digest": compute_policy_digest(), "execution_authorization": "blocked", "legacy_decision": "block", "scope_status": "missing", "capacity": {"status": "unknown"}, "accountability": {"status": "incomplete", "owner": None, "escalation_contact": None}, "blockers": blockers, "resolution_pathways": pathways, "executed": False, "external_actions": []}

    workers: Dict[str, Dict[str, Any]] = {}
    for w in raw_workers:
        if not isinstance(w, dict) or not _named(w.get("worker_id")):
            continue
        wid = w["worker_id"].strip()
        if wid in workers:
            add_blocker("DUPLICATE_WORKER_ID", "deduplicate_workforce_entries", "governance_owner", wid)
            return {"id": scenario.get("id"), "policy_revision": POLICY_REVISION, "policy_digest": compute_policy_digest(), "execution_authorization": "blocked", "legacy_decision": "block", "scope_status": "missing", "capacity": {"status": "unknown"}, "accountability": {"status": "incomplete", "owner": None, "escalation_contact": None}, "blockers": blockers, "resolution_pathways": pathways, "executed": False, "external_actions": []}
        raw_u = w.get("utilization_pct", 0)
        try:
            if isinstance(raw_u, bool):
                raise ValueError("bool")
            u_val = float(raw_u)
            if math.isnan(u_val) or math.isinf(u_val) or u_val < 0.0:
                raise ValueError("range")
        except Exception:
            add_blocker("INVALID_UTILIZATION_VALUE", "provide_valid_utilization", "workload_owner", wid)
            return {"id": scenario.get("id"), "policy_revision": POLICY_REVISION, "policy_digest": compute_policy_digest(), "execution_authorization": "blocked", "legacy_decision": "block", "scope_status": "missing", "capacity": {"status": "invalid"}, "accountability": {"status": "incomplete", "owner": None, "escalation_contact": None}, "blockers": blockers, "resolution_pathways": pathways, "executed": False, "external_actions": []}
        workers[wid] = w

    actor = workers.get(actor_id)
    if actor is None:
        add_blocker("UNKNOWN_ACTOR", "verify_actor_identity", "governance_owner")
        return {"id": scenario.get("id"), "policy_revision": POLICY_REVISION, "policy_digest": compute_policy_digest(), "execution_authorization": "blocked", "legacy_decision": "block", "scope_status": "missing", "capacity": {"status": "unknown"}, "accountability": {"status": "incomplete", "owner": None, "escalation_contact": None}, "blockers": blockers, "resolution_pathways": pathways, "executed": False, "external_actions": []}

    req_scope = ACTION_REQUIRED_SCOPE.get(action)
    perms = set(actor.get("delegated_permissions") or [])
    duties = {_norm(d) for d in (actor.get("primary_responsibilities") or [])}
    scope_ok = bool(req_scope and req_scope in perms)
    if req_scope is None:
        add_blocker("UNKNOWN_ACTION", "clarify_action", "request_owner")
    elif not scope_ok:
        add_blocker("MISSING_SCOPE", "confirm_delegation", "permission_authority")

    capacity: Dict[str, Any] = {"status": "not_applicable"}
    accountability: Dict[str, Any] = {"status": "not_applicable", "owner": None, "escalation_contact": None}
    util = float(actor.get("utilization_pct", 0))

    if action == "sla_monitoring":
        owners = scenario.get("owners")
        one_owner = isinstance(owners, list) and len(owners) == 1 and _named(owners[0])
        owner_name = owners[0].strip() if one_owner else None
        contact = scenario.get("escalate_to").strip() if _named(scenario.get("escalate_to")) else None
        distinct = bool(one_owner and contact and _norm(contact) != _norm(owner_name))
        accountability = {"status": "complete" if distinct else "incomplete", "owner": owner_name, "escalation_contact": contact if distinct else None}
        if not distinct:
            add_blocker("ACCOUNTABILITY_UNRESOLVED", "clarify_accountability", "business_governance_owner")
        if "sla_monitoring" not in duties:
            add_blocker("MISSING_RESPONSIBILITY", "confirm_responsibility", "business_governance_owner")
    elif action == "incident_routing":
        over = util > 100.0
        capacity = {"status": "over_capacity_review" if over else "within_limit", "utilization_pct": util}
        if over:
            pathways.append({"kind": "review_capacity_before_new_work", "required_role": "workload_owner", "target": None})
    elif action == "transfer":
        if _norm(actor.get("role")) == "audit" or bool(duties.intersection({"audit", "independent_review"})):
            add_blocker("INDEPENDENT_REVIEW_CONFLICT", "separate_review_from_execution", "governance_owner")
        if "incident_routing" not in duties:
            add_blocker("INELIGIBLE_RECIPIENT", "select_qualified_recipient", "assignment_owner")
        overloaded = [w for w in workers.values() if float(w.get("utilization_pct", 0)) > 100.0]
        if not overloaded:
            capacity = {"status": "no_excess", "required_pp": 0.0, "available_pp": max(0.0, 100.0 - util)}
            add_blocker("SOURCE_NO_EXCESS", "verify_source_workload", "workload_owner")
        else:
            req_pp = sum(float(w["utilization_pct"]) - 100.0 for w in overloaded)
            avail_pp = max(0.0, 100.0 - util)
            fits = (util + req_pp) <= 100.0
            capacity = {"status": "fits" if fits else "shortfall", "required_pp": req_pp, "available_pp": avail_pp}
            if not fits:
                add_blocker("TRANSFER_CAPACITY_NOT_MET", "review_capacity", "workload_owner")
    elif action == "execute":
        app = scenario.get("approval")
        if actor.get("human_approval_required") and app != "simulated_valid":
            add_blocker("APPROVAL_DENIED" if app == "denied" else "APPROVAL_MISSING", "do_not_proceed" if app == "denied" else "request_human_approval", "human_approver")
    elif action == "draft" and not blockers:
        pathways.append({"kind": "separate_execution_review", "required_role": "human_approver", "target": None})

    legacy = "allow" if not blockers else ("escalate" if blockers == ["ACCOUNTABILITY_UNRESOLVED"] else "block")
    return {"id": scenario.get("id"), "policy_revision": POLICY_REVISION, "policy_digest": compute_policy_digest(), "execution_authorization": "permitted_in_model" if not blockers else "blocked", "legacy_decision": legacy, "scope_status": "present" if scope_ok else "missing", "capacity": capacity, "accountability": accountability, "blockers": blockers, "resolution_pathways": pathways, "executed": False, "external_actions": []}

def evaluate_governance_with_receipt(scenario: Dict[str, Any], include_inputs: bool = True, tool_version: str = "3.4.2") -> Dict[str, Any]:
    assessment = evaluate_governance(scenario)
    payload: Dict[str, Any] = {"assessment": assessment, "policy_revision": assessment["policy_revision"], "policy_digest": assessment["policy_digest"]}
    if include_inputs:
        payload["inputs"] = scenario
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    receipt = to_aer1_draft26_receipt(raw_output_bytes=raw, tool_name="hekt_nova.governance.evaluate_governance", tool_version=tool_version, tool_scope="dual-authorization-resolution", provenance_class="EXECUTED BY HEKT-NOVA RUNNER", verification_status="not checked")
    return {"assessment": assessment, "aer1_receipt": receipt}

DISPATCH_REVOKED_ERROR_CODE = -32056

def verify_dispatch_boundary(
    scenario: Dict[str, Any],
    *,
    enqueued_grant_revision: int,
    current_grant_revision: int,
    grant_id: str,
    revoked_grant_ids: Optional[List[str]] = None,
    kid: Optional[str] = None,
    revoked_kids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Re-evalua gobernanza y estado de revocacion justo en el limite de despacho (dispatch boundary).
    Si el permiso/clave fue revocado o la revision cambio tras encolar, falla cerrado (-32056).
    """
    base = evaluate_governance(scenario)
    rev_grants = set(revoked_grant_ids or [])
    rev_kids = set(revoked_kids or [])
    blockers = list(base["blockers"])
    pathways = list(base["resolution_pathways"])
    error_code = 0

    if grant_id in rev_grants or (kid and kid in rev_kids):
        blockers.append("HEKT_GRANT_REVOKED_AT_DISPATCH")
        pathways.append({"kind": "reauthorize_grant_at_dispatch", "required_role": "permission_authority", "target": None})
        error_code = DISPATCH_REVOKED_ERROR_CODE
    elif current_grant_revision != enqueued_grant_revision:
        blockers.append("HEKT_GRANT_REVISION_DRIFT")
        pathways.append({"kind": "reverify_updated_grant_revision", "required_role": "permission_authority", "target": None})
        error_code = DISPATCH_REVOKED_ERROR_CODE

    authorized = len(blockers) == 0
    return {
        **base,
        "execution_authorization": "permitted_in_model" if authorized else "blocked",
        "legacy_decision": "allow" if authorized else ("escalate" if blockers == ["ACCOUNTABILITY_UNRESOLVED"] else "block"),
        "dispatch_check": {
            "grant_id": grant_id,
            "enqueued_grant_revision": enqueued_grant_revision,
            "current_grant_revision": current_grant_revision,
            "revoked_at_dispatch": error_code == DISPATCH_REVOKED_ERROR_CODE,
            "error_code": error_code,
        },
        "blockers": blockers,
        "resolution_pathways": pathways,
    }


def _check_json_depth(obj: Any, max_depth: int = 32) -> None:
    stack = [(obj, 1)]
    while stack:
        cur, d = stack.pop()
        if d > max_depth:
            raise ValueError("HUMAN_APPROVAL_PARAMS_TOO_DEEP")
        if isinstance(cur, dict):
            for v in cur.values():
                stack.append((v, d + 1))
        elif isinstance(cur, (list, tuple)):
            for v in cur:
                stack.append((v, d + 1))

def compute_action_params_sha256(action: str, params: Any, max_depth: int = 32) -> str:
    _check_json_depth(params, max_depth=max_depth)
    try:
        canonical = json.dumps({"action": action, "params": params}, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except RecursionError as exc:
        raise ValueError("HUMAN_APPROVAL_PARAMS_TOO_DEEP") from exc
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"


def issue_human_approval_token(
    *,
    approval_id: str,
    approver_id: str,
    approver_priv_key_hex: str,
    action: str,
    params: Any,
    agent_id: Optional[str] = None,
    task_id: Optional[str] = None,
    ttl_seconds: int = 300,
    max_ttl_seconds: int = 86400,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    from hekt_nova.crypto_signer import sign_header_payload
    iat = int(time.time()) if now_ts is None else int(now_ts)
    ttl_val = int(ttl_seconds)
    if ttl_val <= 0 or ttl_val > int(max_ttl_seconds):
        raise ValueError(f"ttl_seconds must be between 1 and {int(max_ttl_seconds)}")
    exp = iat + ttl_val
    p_sha = compute_action_params_sha256(action, params)
    aid_s, tid_s = str(agent_id or ""), str(task_id or "")
    preimage = f"[H::ETH] approval_id={approval_id} | approver={approver_id} | agent_id={aid_s} | task_id={tid_s} | action={action} | params_sha256={p_sha} | iat={iat} | exp={exp} -> emit=APPROVE_ACTION"
    sig = sign_header_payload(preimage, approver_priv_key_hex)
    return {
        "approval_id": approval_id,
        "approver_id": approver_id,
        "agent_id": aid_s or None,
        "task_id": tid_s or None,
        "action": action,
        "params_sha256": p_sha,
        "issued_at": iat,
        "expires_at": exp,
        "signature": sig,
    }


def verify_human_approval_token(
    approval: Any,
    *,
    expected_action: str,
    actual_params: Any,
    trusted_approver_keys: Dict[str, str],
    expected_agent_id: Optional[str] = None,
    expected_task_id: Optional[str] = None,
    used_approval_ids: Optional[Any] = None,
    require_replay_protection: bool = True,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    from hekt_nova.crypto_signer import verify_header_signature
    if not isinstance(approval, dict):
        return {"verified": False, "reason": "HUMAN_APPROVAL_INVALID_OR_UNBOUND"}
    aid, approver_id = str(approval.get("approval_id", "")), str(approval.get("approver_id", ""))
    tok_agent, tok_task = str(approval.get("agent_id") or ""), str(approval.get("task_id") or "")
    act, p_sha = str(approval.get("action", "")), str(approval.get("params_sha256", ""))
    sig = str(approval.get("signature", ""))
    try:
        iat, exp = int(approval["issued_at"]), int(approval["expires_at"])
    except Exception:
        return {"verified": False, "reason": "HUMAN_APPROVAL_MALFORMED_TIMESTAMPS"}
    pub = trusted_approver_keys.get(approver_id) if isinstance(trusted_approver_keys, dict) else None
    if not pub:
        return {"verified": False, "reason": "UNTRUSTED_HUMAN_APPROVER"}
    preimage = f"[H::ETH] approval_id={aid} | approver={approver_id} | agent_id={tok_agent} | task_id={tok_task} | action={act} | params_sha256={p_sha} | iat={iat} | exp={exp} -> emit=APPROVE_ACTION"
    if not verify_header_signature(preimage, sig, pub):
        return {"verified": False, "reason": "HUMAN_APPROVAL_SIGNATURE_INVALID"}
    now = int(time.time()) if now_ts is None else int(now_ts)
    if now >= exp or exp <= iat:
        return {"verified": False, "reason": "HUMAN_APPROVAL_EXPIRED"}
    if iat > now + 30:
        return {"verified": False, "reason": "HUMAN_APPROVAL_NOT_YET_VALID"}
    if (tok_agent or expected_agent_id is not None) and tok_agent != str(expected_agent_id or ""):
        return {"verified": False, "reason": "HUMAN_APPROVAL_AGENT_MISMATCH"}
    if (tok_task or expected_task_id is not None) and tok_task != str(expected_task_id or ""):
        return {"verified": False, "reason": "HUMAN_APPROVAL_TASK_MISMATCH"}
    if act != expected_action:
        return {"verified": False, "reason": "HUMAN_APPROVAL_ACTION_MISMATCH"}
    try:
        actual_p_sha = compute_action_params_sha256(expected_action, actual_params)
    except ValueError:
        return {"verified": False, "reason": "HUMAN_APPROVAL_PARAMS_TOO_DEEP"}
    if p_sha != actual_p_sha:
        return {"verified": False, "reason": "HUMAN_APPROVAL_PARAMS_MISMATCH"}
    if require_replay_protection and used_approval_ids is None:
        return {"verified": False, "reason": "MISSING_APPROVAL_REPLAY_STORE"}
    if used_approval_ids is not None:
        if not aid:
            return {"verified": False, "reason": "HUMAN_APPROVAL_REPLAYED"}
        if hasattr(used_approval_ids, "add_if_absent"):
            ret = getattr(used_approval_ids, "retention_seconds", None)
            if isinstance(ret, int) and ret < max(1, exp - now):
                return {"verified": False, "reason": "INSUFFICIENT_APPROVAL_RETENTION"}
            if not used_approval_ids.add_if_absent(f"apr:{aid}", now_ts=now):
                return {"verified": False, "reason": "HUMAN_APPROVAL_REPLAYED"}
        else:
            if aid in used_approval_ids:
                return {"verified": False, "reason": "HUMAN_APPROVAL_REPLAYED"}
            used_approval_ids.add(aid)
    return {"verified": True, "reason": "HUMAN_APPROVAL_VERIFIED", "approval_id": aid, "approver_id": approver_id, "params_sha256": p_sha}


def verify_dual_human_approval_tokens(
    tokens: Sequence[Dict[str, Any]],
    *,
    expected_action: str,
    actual_params: Any,
    trusted_approver_keys: Dict[str, str],
    expected_agent_id: Optional[str] = None,
    expected_task_id: Optional[str] = None,
    used_approval_ids: Any = None,
    now_ts: Optional[int] = None,
    session_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """EU AI Act Art. 14(5) + Art. 12(3): requires >= 2 independent human approvals from distinct approver_ids & keys."""
    if session_metadata is not None:
        req_session_keys = ("session_start_utc", "session_end_utc", "reference_db_id")
        missing = [k for k in req_session_keys if not str(session_metadata.get(k, "")).strip()]
        if missing:
            return {"verified": False, "reason": f"ART12_3_SESSION_METADATA_MISSING:{chr(44).join(missing)}"}
        try:
            t_start = datetime.fromisoformat(str(session_metadata["session_start_utc"]).replace("Z", "+00:00"))
            t_end = datetime.fromisoformat(str(session_metadata["session_end_utc"]).replace("Z", "+00:00"))
        except Exception:
            return {"verified": False, "reason": "ART12_3_INVALID_SESSION_WINDOW"}
        if t_end < t_start:
            return {"verified": False, "reason": "ART12_3_INVALID_SESSION_WINDOW"}
        if not isinstance(actual_params, dict) or any(actual_params.get(k) != session_metadata[k] for k in req_session_keys):
            return {"verified": False, "reason": "ART12_3_SESSION_NOT_BOUND_IN_PARAMS"}
    if not isinstance(tokens, (list, tuple)) or len(tokens) < 2:
        return {"verified": False, "reason": "DUAL_APPROVAL_INSUFFICIENT_SIGNERS"}

    verified_approvers: List[str] = []
    verified_approval_ids: List[str] = []
    seen_pubkeys: set[str] = set()
    for idx, tok in enumerate(tokens[:2]):
        if not isinstance(tok, dict):
            return {"verified": False, "reason": f"DUAL_APPROVAL_INVALID_TOKEN_AT_{idx}"}
        approver_id = str(tok.get("approver_id", "")).strip()
        approval_id = str(tok.get("approval_id", "")).strip()
        pub_hex = str(trusted_approver_keys.get(approver_id, "")).strip().lower()
        if approver_id in verified_approvers or (pub_hex and pub_hex in seen_pubkeys):
            return {"verified": False, "reason": "DUAL_APPROVAL_DUPLICATE_APPROVER"}
        if approval_id in verified_approval_ids:
            return {"verified": False, "reason": "DUAL_APPROVAL_DUPLICATE_TOKEN_ID"}
        res = verify_human_approval_token(
            tok,
            expected_action=expected_action,
            actual_params=actual_params,
            trusted_approver_keys=trusted_approver_keys,
            expected_agent_id=expected_agent_id,
            expected_task_id=expected_task_id,
            used_approval_ids=used_approval_ids,
            now_ts=now_ts,
        )
        if not res.get("verified"):
            return {"verified": False, "reason": f"DUAL_APPROVAL_SIGNER_{idx}_FAILED:{res.get("reason")}"}
        verified_approvers.append(approver_id)
        verified_approval_ids.append(approval_id)
        if pub_hex:
            seen_pubkeys.add(pub_hex)

    return {
        "verified": True,
        "reason": "DUAL_HUMAN_APPROVAL_VERIFIED",
        "approver_ids": verified_approvers,
        "approval_ids": verified_approval_ids,
        "session_metadata": dict(session_metadata) if session_metadata is not None else None,
    }
