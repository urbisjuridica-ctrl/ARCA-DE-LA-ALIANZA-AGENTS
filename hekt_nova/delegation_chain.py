import hashlib
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set
from hekt_nova.hekt_external_verifier import parse_hekt_header, verify_message, canonicalize_text_bytes
from hekt_nova.agent_runtime import SignedAgentEmitter

ZERO_PARENT_HASH = "0" * 64

class DelegationChainError(PermissionError):
    def __init__(self, reason: str, hop_index: int = -1):
        self.reason = reason
        self.hop_index = hop_index
        super().__init__(f"HEKT delegation chain fail-closed at hop {hop_index}: {reason}")

def _normalize_scope(actions: Iterable[str]) -> List[str]:
    cleaned = sorted({a.strip().upper() for a in actions if a and a.strip()})
    if not cleaned:
        raise ValueError("Delegation scope cannot be empty")
    return cleaned

def emit_root_delegation(
    emitter: SignedAgentEmitter,
    domain: str,
    action: str,
    allowed_scope: Iterable[str],
    fields: Optional[Dict[str, str]] = None,
    body: Optional[str] = None,
) -> List[str]:
    """Inicia una cadena de delegación verificable (hop 0) con alcance acotado."""
    scope_list = _normalize_scope(allowed_scope)
    if action.upper() not in scope_list:
        raise DelegationChainError("ROOT_ACTION_OUTSIDE_SCOPE", hop_index=0)
    hop_fields = {
        "depth": "0",
        "parent_sha256": ZERO_PARENT_HASH,
        "scope": ",".join(scope_list),
        "nonce": __import__("os").urandom(12).hex(),
        **(fields or {}),
    }
    res = emitter.emit_verified(domain, action, hop_fields, body=body or "")
    if res["status"] != "VALID":
        raise DelegationChainError(res["reason"], hop_index=0)
    return [res["message"]]

def extend_delegation_hop(
    chain: Sequence[str],
    emitter: SignedAgentEmitter,
    domain: str,
    action: str,
    delegated_scope: Optional[Iterable[str]] = None,
    fields: Optional[Dict[str, str]] = None,
    body: Optional[str] = None,
) -> List[str]:
    """Añade un nuevo eslabón firmado vinculado criptográficamente al hash del salto padre."""
    if not chain:
        raise DelegationChainError("EMPTY_DELEGATION_CHAIN", hop_index=0)
    if len(chain) >= MAX_DELEGATION_HOPS:
        raise DelegationChainError("DELEGATION_CHAIN_TOO_LONG", hop_index=0)
    parent_msg = chain[-1]
    parent_line = parent_msg.replace("\r\n", "\n").split("\n", 1)[0]
    parsed_parent, err = parse_hekt_header(parent_line)
    if err or not parsed_parent:
        raise DelegationChainError(f"INVALID_PARENT_HEADER:{err}", hop_index=len(chain) - 1)

    parent_depth = int(parsed_parent.fields.get("depth", "-1"))
    parent_scope = set(_normalize_scope(parsed_parent.fields.get("scope", "").split(",")))
    child_scope = _normalize_scope(delegated_scope) if delegated_scope is not None else sorted(parent_scope)

    if not set(child_scope).issubset(parent_scope):
        raise DelegationChainError("SCOPE_ESCALATION_REJECTED", hop_index=len(chain))
    if action.upper() not in child_scope:
        raise DelegationChainError("ACTION_OUTSIDE_DELEGATED_SCOPE", hop_index=len(chain))

    parent_digest = hashlib.sha256(parent_msg.encode("utf-8")).hexdigest()
    hop_fields = {
        "depth": str(parent_depth + 1),
        "parent_sha256": parent_digest,
        "scope": ",".join(child_scope),
        "nonce": __import__("os").urandom(12).hex(),
        **(fields or {}),
    }
    res = emitter.emit_verified(domain, action, hop_fields, body=body or "")
    if res["status"] != "VALID":
        raise DelegationChainError(res["reason"], hop_index=len(chain))
    return [*chain, res["message"]]

MAX_DELEGATION_HOPS = 64

def verify_delegation_chain(
    chain: Sequence[str],
    trusted_keys: Dict[str, str],
    expected_audiences: Optional[Sequence[Optional[str]]] = None,
    nonce_store: Optional[object] = None,
    seen_nonces: Optional[Set[str]] = None,
    max_clock_skew: int = 300,
    max_hops: int = MAX_DELEGATION_HOPS,
) -> Dict[str, Any]:
    """Verifica fail-closed todos los saltos de una cadena multi-agente, su enlace SHA-256 y no-escalada de scope."""
    if not chain:
        raise DelegationChainError("EMPTY_DELEGATION_CHAIN", hop_index=0)
    if len(chain) > max_hops:
        raise DelegationChainError("DELEGATION_CHAIN_TOO_LONG", hop_index=0)

    nonces = seen_nonces if seen_nonces is not None else set()
    prev_digest = ZERO_PARENT_HASH
    prev_scope: Optional[Set[str]] = None
    verified_hops: List[Dict[str, Any]] = []

    for idx, msg in enumerate(chain):
        parts = msg.replace("\r\n", "\n").split("\n", 1)
        body = parts[1] if len(parts) > 1 else ""
        exp_aud = expected_audiences[idx] if expected_audiences and idx < len(expected_audiences) else None

        ver = verify_message(
            msg,
            canonical_bytes=canonicalize_text_bytes(body) if body else None,
            trusted_keys=trusted_keys,
            expected_audience=exp_aud,
            nonce_store=nonce_store,
            seen_nonces=nonces,
            max_clock_skew=max_clock_skew,
        )
        if ver.status != "VALID":
            raise DelegationChainError(ver.reason, hop_index=idx)

        parsed, err = parse_hekt_header(parts[0])
        if err or not parsed:
            raise DelegationChainError(f"PARSE_ERROR:{err}", hop_index=idx)

        depth_str = parsed.fields.get("depth", "")
        if not depth_str.isdigit() or int(depth_str) != idx:
            raise DelegationChainError("BROKEN_CHAIN_DEPTH", hop_index=idx)

        parent_sha = parsed.fields.get("parent_sha256", "")
        if parent_sha != prev_digest:
            raise DelegationChainError("PARENT_HASH_MISMATCH", hop_index=idx)

        raw_scope = parsed.fields.get("scope", "")
        if not raw_scope:
            raise DelegationChainError("MISSING_DELEGATION_SCOPE", hop_index=idx)
        cur_scope = set(_normalize_scope(raw_scope.split(",")))

        if prev_scope is not None and not cur_scope.issubset(prev_scope):
            raise DelegationChainError("SCOPE_ESCALATION_REJECTED", hop_index=idx)
        if parsed.action not in cur_scope:
            raise DelegationChainError("ACTION_OUTSIDE_DELEGATED_SCOPE", hop_index=idx)

        prev_digest = hashlib.sha256(msg.encode("utf-8")).hexdigest()
        prev_scope = cur_scope
        verified_hops.append({
            "hop": idx,
            "kid": parsed.fields.get("kid"),
            "action": parsed.action,
            "scope": sorted(cur_scope),
            "digest": prev_digest,
        })

    return {
        "status": "VALID",
        "hops": len(verified_hops),
        "effective_scope": sorted(prev_scope or []),
        "chain_summary": verified_hops,
    }
