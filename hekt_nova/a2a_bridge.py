import hmac
import hashlib
import json
from typing import Any, Dict, List, Optional
from hekt_nova.hekt_external_verifier import verify_message, canonicalize_text_bytes, VerificationResult, ALLOWED_DOMAINS, HIGH_TRUST_DOMAINS
from hekt_nova.__version__ import __version__

HEKT_A2A_MIME = "application/hekt-nova"
HEKT_A2A_EXTENSION_URI = "https://github.com/urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS/blob/main/docs/A2A_EXTENSION_SPEC.md"

def compute_agent_card_sha256(agent_card: Dict[str, Any]) -> str:
    """Calcula el digest SHA-256 canónico de una AgentCard A2A (/.well-known/agent.json)."""
    canonical = json.dumps(agent_card, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

def build_a2a_agent_card(
    name: str,
    description: str,
    url: str,
    agent_version: str = __version__,
    skills: Optional[List[Dict[str, Any]]] = None,
    protocol_version: str = "0.3.0",
    default_input_modes: Optional[List[str]] = None,
    default_output_modes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Construye una Agent Card estricta compatible con A2A v0.3.0 declarando la extensión opcional HEKT-NOVA."""
    normalized_skills: List[Dict[str, Any]] = []
    for s in (skills or []):
        if not isinstance(s, dict):
            raise ValueError("Each skill entry must be a dict")
        item = dict(s)
        tags = item.get("tags")
        if not isinstance(tags, list) or not tags or not all(isinstance(t, str) and t.strip() for t in tags):
            item["tags"] = ["hekt-nova", "verifiable-audit"]
        normalized_skills.append(item)

    if not normalized_skills:
        normalized_skills.append(
            {
                "id": "hekt-nova-verify",
                "name": "HEKT-NOVA Fail-Closed Attestation & Audit",
                "description": "Verifies Ed25519 signed HEKT-NOVA claims against canonical SHA-256 artifacts.",
                "tags": ["hekt-nova", "ed25519", "audit", "fail-closed"],
            }
        )

    return {
        "name": name,
        "description": description,
        "url": url,
        "version": agent_version,
        "protocolVersion": protocol_version,
        "defaultInputModes": list(default_input_modes or ["text/plain", HEKT_A2A_MIME]),
        "defaultOutputModes": list(default_output_modes or ["text/plain", HEKT_A2A_MIME]),
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "extensions": [
                {
                    "uri": HEKT_A2A_EXTENSION_URI,
                    "description": f"HEKT-NOVA v{__version__} deterministic telegraph notation & Ed25519 Claim vs. Check verification",
                    "required": False,
                    "params": {
                        "version": __version__,
                        "supported_domains": sorted(ALLOWED_DOMAINS),
                        "high_trust_domains": sorted(HIGH_TRUST_DOMAINS),
                        "signature_alg": "Ed25519",
                        "hash_algorithm": "sha256",
                        "replay_window_seconds": 300,
                        "mime_type": HEKT_A2A_MIME,
                        "fallback": "text/plain",
                    },
                }
            ],
        },
        "skills": normalized_skills,
    }

def validate_a2a_agent_card(agent_card: Dict[str, Any]) -> Dict[str, Any]:
    """Valida fail-closed una AgentCard frente al esquema estricto de A2A v0.3.0 (incluyendo skills.tags)."""
    errors: List[str] = []
    if not isinstance(agent_card, dict):
        return {"valid": False, "errors": ["AGENT_CARD_NOT_OBJECT"]}

    for req_str in ("name", "description", "url", "version", "protocolVersion"):
        val = agent_card.get(req_str)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"MISSING_OR_EMPTY_{req_str.upper()}")
    if isinstance(agent_card.get("protocolVersion"), str) and agent_card.get("protocolVersion").strip() and agent_card.get("protocolVersion") != "0.3.0":
        errors.append("UNSUPPORTED_PROTOCOL_VERSION")

    for mode_key in ("defaultInputModes", "defaultOutputModes"):
        modes = agent_card.get(mode_key)
        if not isinstance(modes, list) or not modes or not all(isinstance(m, str) and m.strip() for m in modes):
            errors.append(f"INVALID_{mode_key.upper()}")

    if not isinstance(agent_card.get("capabilities"), dict):
        errors.append("MISSING_CAPABILITIES_OBJECT")

    skills = agent_card.get("skills")
    if not isinstance(skills, list) or not skills:
        errors.append("MISSING_OR_EMPTY_SKILLS")
    else:
        for idx, sk in enumerate(skills):
            if not isinstance(sk, dict):
                errors.append(f"SKILL_{idx}_NOT_OBJECT")
                continue
            for sk_str in ("id", "name", "description"):
                if not isinstance(sk.get(sk_str), str) or not str(sk.get(sk_str)).strip():
                    errors.append(f"SKILL_{idx}_MISSING_{sk_str.upper()}")
            tags = sk.get("tags")
            if not isinstance(tags, list) or not tags or not all(isinstance(t, str) and t.strip() for t in tags):
                errors.append(f"SKILL_{idx}_MISSING_OR_EMPTY_TAGS")

    return {"valid": len(errors) == 0, "errors": errors}

def wrap_hekt_a2a_part(hekt_message: str, human_summary: Optional[str] = None) -> Dict[str, Any]:
    """Envuelve un mensaje firmado HEKT-NOVA en un Message A2A (Part principal application/hekt-nova + fallback legible opcional)."""
    parts: List[Dict[str, Any]] = [{"kind": "data", "mimeType": HEKT_A2A_MIME, "data": hekt_message}]
    if human_summary:
        parts.append({"kind": "text", "text": human_summary})
    return {"role": "agent", "parts": parts}

def emit_card_bound_a2a_message(
    emitter: Any,
    agent_card: Dict[str, Any],
    domain: str,
    action: str,
    fields: Optional[Dict[str, Any]] = None,
    body: Optional[str] = None,
    skill_id: Optional[str] = None,
    human_summary: Optional[str] = None,
) -> Dict[str, Any]:
    """Emite y envuelve un Message A2A firmado vinculando `card_sha256` (y `skill` opcional) a la AgentCard declarada."""
    bound_fields: Dict[str, Any] = dict(fields or {})
    bound_fields["card_sha256"] = compute_agent_card_sha256(agent_card)
    if skill_id:
        bound_fields["skill"] = skill_id
    signed = emitter.emit_verified(domain, action, bound_fields, body=body)
    if signed.get("status") != "VALID":
        raise ValueError(f"Failed to emit card-bound A2A message: {signed}")
    return wrap_hekt_a2a_part(signed["message"], human_summary=human_summary)

def verify_a2a_message(
    a2a_message: Dict[str, Any],
    trusted_keys: Optional[Dict[str, str]] = None,
    expected_audience: Optional[str] = None,
    seen_nonces: Optional[set] = None,
    expected_agent_card: Optional[Dict[str, Any]] = None,
) -> VerificationResult:
    """Extrae el Part application/hekt-nova de una Task/Message A2A y aplica verify_message() + contraste opcional con AgentCard."""
    parts = a2a_message.get("parts") if isinstance(a2a_message, dict) else None
    if not isinstance(parts, list) or not parts:
        return VerificationResult(status="REJECTED", reason="A2A_EMPTY_PARTS")
    hekt_parts = [p for p in parts if isinstance(p, dict) and p.get("mimeType") == HEKT_A2A_MIME]
    if not hekt_parts:
        return VerificationResult(status="REJECTED", reason="A2A_MISSING_HEKT_PART")
    if len(hekt_parts) > 1:
        return VerificationResult(status="REJECTED", reason="A2A_MULTIPLE_HEKT_PARTS")
    payload = hekt_parts[0].get("data")
    if not isinstance(payload, str):
        return VerificationResult(status="REJECTED", reason="A2A_INVALID_HEKT_PAYLOAD_TYPE")
    parts_msg = payload.replace("\r\n", "\n").split("\n", 1)
    body_msg = parts_msg[1] if len(parts_msg) > 1 else ""
    res = verify_message(
        payload,
        canonical_bytes=canonicalize_text_bytes(body_msg) if body_msg else None,
        trusted_keys=trusted_keys,
        expected_audience=expected_audience,
        seen_nonces=seen_nonces,
    )
    if res.status != "VALID" or expected_agent_card is None:
        return res

    hdr_part = parts_msg[0].split(" -> ", 1)[0]
    hdr_fields = dict(item.strip().split()[-1].split("=", 1) for item in hdr_part.split(" | ") if "=" in item)
    expected_card_hash = compute_agent_card_sha256(expected_agent_card)
    if hdr_fields.get("card_sha256") != expected_card_hash:
        return VerificationResult(status="REJECTED", reason="AGENT_CARD_HASH_MISMATCH")

    declared_skill = hdr_fields.get("skill") or hdr_fields.get("tool")
    if declared_skill:
        allowed_skills = {
            s.get("id") or s.get("name")
            for s in expected_agent_card.get("skills", [])
            if isinstance(s, dict)
        }
        if declared_skill not in allowed_skills:
            return VerificationResult(status="REJECTED", reason="UNDECLARED_CARD_SKILL")
    return res

def verify_a2a_handoff(
    request_payload: Dict[str, Any],
    response_payload: Dict[str, Any],
    *,
    expected_task_id: Optional[str] = None,
    expected_marker: Optional[str] = None,
    expected_result_hash: Optional[str] = None,
    nonce: Optional[str] = None,
    seen_nonces: Optional[set] = None,
    require_committed_result_hash: bool = True,
    require_nonce_controls: bool = True,
) -> Dict[str, Any]:
    """
    Valida de forma cerrada (fail-closed) una entrega A2A:
      1. Coincidencia exacta de jsonrpc.id entre peticion y respuesta.
      2. Fijacion de taskId (si la respuesta devuelve un objeto task o se espera un taskId).
      3. Presencia del marcador esperado (no basta con status.state == 'completed').
      4. Vinculacion de request_hash, result_hash y control anti-replay de nonce.
    """
    req_raw = json.dumps(request_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    res_raw = json.dumps(response_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    request_hash = f"sha256:{hashlib.sha256(req_raw).hexdigest()}"
    result_hash = f"sha256:{hashlib.sha256(res_raw).hexdigest()}"

    def _fail(reason: str, code: int = -32602) -> Dict[str, Any]:
        return {
            "verified": False,
            "reason": reason,
            "error_code": code,
            "request_hash": request_hash,
            "result_hash": result_hash,
        }

    if require_nonce_controls and (not isinstance(nonce, str) or not nonce.strip() or seen_nonces is None):
        return _fail("MISSING_NONCE_REPLAY_CONTROLS", code=-32051)
    if nonce is not None and seen_nonces is not None and nonce in seen_nonces:
        return _fail("HEKT_REPLAY_NONCE_REUSED", code=-32051)
    if require_committed_result_hash and (not isinstance(expected_result_hash, str) or not expected_result_hash.strip()):
        return _fail("MISSING_EXPECTED_RESULT_HASH")
    if isinstance(expected_result_hash, str) and expected_result_hash.strip():
        exp_norm = expected_result_hash.strip().lower()
        if not exp_norm.startswith("sha256:"):
            exp_norm = f"sha256:{exp_norm}"
        if not hmac.compare_digest(result_hash, exp_norm):
            return _fail("RESULT_HASH_MISMATCH")

    req_id = request_payload.get("id")
    res_id = response_payload.get("id")
    if req_id is None or res_id != req_id:
        return _fail("RPC_ID_MISMATCH")

    if "error" in response_payload:
        return _fail("JSONRPC_ERROR_RETURNED")

    result = response_payload.get("result")
    if not isinstance(result, dict):
        return _fail("INVALID_RESULT_OBJECT")

    actual_task_id = result.get("id") if result.get("kind") == "task" else result.get("taskId")
    if expected_task_id is not None and actual_task_id != expected_task_id:
        return _fail("TASK_ID_MISMATCH")

    collected_texts: List[str] = []
    for p in result.get("parts") or []:
        if isinstance(p, dict) and isinstance(p.get("text"), str):
            collected_texts.append(p["text"])
    for art in result.get("artifacts") or []:
        if isinstance(art, dict):
            for p in art.get("parts") or []:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    collected_texts.append(p["text"])
    status_msg = (result.get("status") or {}).get("message") if isinstance(result.get("status"), dict) else None
    if isinstance(status_msg, dict):
        for p in status_msg.get("parts") or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                collected_texts.append(p["text"])

    joined = "\n".join(collected_texts)
    if expected_marker and expected_marker not in joined:
        return _fail("MISSING_EXPECTED_MARKER")

    if nonce is not None and seen_nonces is not None:
        seen_nonces.add(nonce)

    return {
        "verified": True,
        "reason": "HANDOFF_CORRELATED",
        "error_code": 0,
        "rpc_id": req_id,
        "task_id": actual_task_id,
        "request_hash": request_hash,
        "result_hash": result_hash,
    }

import re as _re

_STRICT_CHALLENGE_TOKEN_RE = _re.compile(r"^[A-Za-z0-9._-]{6,128}$")
_EXPLICIT_TEXT_CHALLENGE_RE = _re.compile(r"(?:^|[\s;,(])challenge\s*[:=]\s*([A-Za-z0-9._-]{6,128})(?=$|[\s;,)])")

def parse_a2a_challenge(
    message: Dict[str, Any],
    *,
    max_text_bytes: int = 2048,
) -> Dict[str, Any]:
    """
    Extrae de forma cerrada (fail-closed) un token de reto A2A desde `params.message`:
      1. Prioriza `DataPart` estructurado (`kind == 'data'`, `data.challenge` cumpliendo `^[A-Za-z0-9._-]{6,128}$`).
      2. En `TextPart` (`kind == 'text'`), exige clave explícita `challenge:<token>` o `challenge=<token>`
         con token sin dos puntos (`:`), evitando capturar prefijos externos como `ARIA-HELLO:<token>`.
      3. Rechaza mensajes vacíos, ambiguos (múltiples retos distintos) o sin contrato explícito (`-32602`).
    """
    if not isinstance(message, dict):
        return {"valid": False, "reason": "INVALID_MESSAGE_OBJECT", "error_code": -32602}

    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        return {"valid": False, "reason": "EMPTY_MESSAGE_PARTS", "error_code": -32602}

    found_tokens: List[str] = []
    source = "none"

    for p in parts:
        if not isinstance(p, dict):
            continue
        kind = p.get("kind")
        if kind == "data" and isinstance(p.get("data"), dict):
            raw_ch = p["data"].get("challenge")
            if raw_ch is not None:
                if not isinstance(raw_ch, str) or not _STRICT_CHALLENGE_TOKEN_RE.match(raw_ch):
                    return {"valid": False, "reason": "INVALID_DATA_CHALLENGE_FORMAT", "error_code": -32602}
                found_tokens.append(raw_ch)
                source = "data_part"
        elif kind == "text" and isinstance(p.get("text"), str):
            txt = p["text"]
            if len(txt.encode("utf-8")) > max_text_bytes:
                return {"valid": False, "reason": "TEXT_PART_EXCEEDS_MAX_BYTES", "error_code": -32602}
            matches = _EXPLICIT_TEXT_CHALLENGE_RE.findall(txt)
            if matches:
                found_tokens.extend(matches)
                if source == "none":
                    source = "text_part"

    unique_tokens = list(dict.fromkeys(found_tokens))
    if not unique_tokens:
        return {"valid": False, "reason": "MISSING_EXPLICIT_CHALLENGE", "error_code": -32602}
    if len(unique_tokens) > 1:
        return {"valid": False, "reason": "AMBIGUOUS_MULTIPLE_CHALLENGES", "error_code": -32602}

    return {
        "valid": True,
        "reason": "CHALLENGE_EXTRACTED",
        "error_code": 0,
        "challenge": unique_tokens[0],
        "source": source,
    }
