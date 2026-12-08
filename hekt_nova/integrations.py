import functools
import json
from typing import Any, Callable, Dict, Optional, Set
from hekt_nova.hekt_external_verifier import verify_message, canonicalize_text_bytes
from hekt_nova.agent_runtime import SignedAgentEmitter

class HektVerificationError(PermissionError):
    def __init__(self, reason: str, status: str = "REJECTED"):
        self.reason = reason
        self.status = status
        super().__init__(f"HEKT-NOVA fail-closed block ({status}): {reason}")

def _serialize_payload(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def verify_node_handoff(
    signed_envelope: str,
    trusted_keys: Dict[str, str],
    expected_audience: Optional[str] = None,
    nonce_store: Optional[object] = None,
    seen_nonces: Optional[Set[str]] = None,
    max_clock_skew: int = 300,
) -> str:
    """Verifica fail-closed un paquete firmado entre nodos de LangGraph/CrewAI y devuelve el cuerpo verificado."""
    parts = signed_envelope.replace("\r\n", "\n").split("\n", 1)
    body = parts[1] if len(parts) > 1 else ""
    res = verify_message(
        signed_envelope,
        canonical_bytes=canonicalize_text_bytes(body) if body else None,
        trusted_keys=trusted_keys,
        expected_audience=expected_audience,
        seen_nonces=seen_nonces,
        nonce_store=nonce_store,
        max_clock_skew=max_clock_skew,
    )
    if res.status != "VALID":
        raise HektVerificationError(reason=res.reason, status=res.status)
    return body

def hekt_verified_node(
    emitter: SignedAgentEmitter,
    domain: str = "AUD",
    action: str = "VERIFY_TRACE",
    fields: Optional[Dict[str, str]] = None,
    output_key: str = "hekt_envelope",
):
    """Decorador plug-and-play para nodos LangGraph / CrewAI / flujos multi-agente."""
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            raw_out = fn(*args, **kwargs)
            body_text = _serialize_payload(raw_out)
            meta = {"node": fn.__name__, **(fields or {})}
            signed = emitter.emit_verified(domain, action, meta, body=body_text)
            if signed["status"] != "VALID":
                raise HektVerificationError(reason=signed["reason"], status=signed["status"])
            if isinstance(raw_out, dict):
                return {**raw_out, output_key: signed["message"]}
            return signed["message"]
        return wrapper
    return decorator

def hekt_require_verified_input(
    trusted_keys: Dict[str, str],
    expected_audience: Optional[str] = None,
    input_key: str = "hekt_envelope",
    nonce_store: Optional[object] = None,
    seen_nonces: Optional[Set[str]] = None,
    max_clock_skew: int = 300,
):
    """Decorador guard fail-closed para nodos receptores en grafos multi-agente."""
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            first = args[0] if args else kwargs.get("state")
            envelope = first.get(input_key) if isinstance(first, dict) else first
            if not isinstance(envelope, str) or not envelope.strip():
                raise HektVerificationError(reason="MISSING_HEKT_ENVELOPE")
            verify_node_handoff(
                envelope,
                trusted_keys=trusted_keys,
                expected_audience=expected_audience,
                nonce_store=nonce_store,
                seen_nonces=seen_nonces,
                max_clock_skew=max_clock_skew,
            )
            return fn(*args, **kwargs)
        return wrapper
    return decorator
