"""
HEKT-NOVA v3.0.6 — Historial de Claves Append-Only y Revocación No Retroactiva (`key_history.py`).
Implementa la separación entre:
  - El trabajo realizado (Work record)
  - La atestación en el instante de firma `ts` (Attestation at signing time)
  - El historial de estado de la clave (Key history: REGISTERED / ROTATED / REVOKED)

Principios normativos:
  1. Un evento posterior de revocación nunca reescribe ni invalida retroactivamente firmas emitidas
     antes de `effective_ts` (`signing_time_valid = True`).
  2. Si se declara un `claimed_compromise_ts` anterior sin anclaje externo (`external_anchor_sha256`),
     el ordenamiento temporal se reporta explícitamente como `compromise_ordering = "not checked"` (AER-1).
"""
import hashlib
import json
import os
from typing import Any, Dict, List, Optional
from hekt_nova.hekt_external_verifier import parse_hekt_header, verify_message

class KeyHistoryStore:
    """Almacén append-only encadenado por SHA-256 para eventos del ciclo de vida de claves Ed25519."""

    def __init__(self, history_path: Optional[str] = None) -> None:
        self.history_path = history_path
        self._events: List[Dict[str, Any]] = []
        if history_path and os.path.exists(history_path):
            with open(history_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        self._events.append(json.loads(line))

    def _append_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        prev_hash = self._events[-1]["row_hash"] if self._events else ("0" * 64)
        record = {**event, "prev_hash": prev_hash}
        record["row_hash"] = hashlib.sha256(
            json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self._events.append(record)
        if self.history_path:
            with open(self.history_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def register_key(
        self,
        kid: str,
        pubkey_hex: str,
        valid_from_ts: int,
        agent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._append_event(
            {
                "event": "REGISTERED",
                "kid": kid,
                "pubkey_hex": pubkey_hex.lower(),
                "effective_ts": int(valid_from_ts),
                "agent_id": agent_id or "",
            }
        )

    def revoke_key(
        self,
        kid: str,
        revoked_at_ts: int,
        reason: str = "KEY_ROTATED_OR_REVOKED",
        claimed_compromise_ts: Optional[int] = None,
        external_anchor_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        ev: Dict[str, Any] = {
            "event": "REVOKED",
            "kid": kid,
            "effective_ts": int(revoked_at_ts),
            "reason": reason,
        }
        if claimed_compromise_ts is not None:
            ev["claimed_compromise_ts"] = int(claimed_compromise_ts)
            ev["external_anchor_sha256"] = external_anchor_sha256
            ev["compromise_ordering"] = "verified" if external_anchor_sha256 else "not checked"
        return self._append_event(ev)

    def evaluate_key_at(self, kid: str, signing_ts: int) -> Dict[str, Any]:
        """Evalúa el estado histórico de `kid` exactamente en el instante `signing_ts`."""
        reg = next((e for e in self._events if e["kid"] == kid and e["event"] == "REGISTERED"), None)
        if not reg:
            return {"status": "UNKNOWN_KEY_ID", "pubkey_hex": None, "key_status_at_ts": "UNKNOWN"}

        if signing_ts < int(reg["effective_ts"]):
            return {
                "status": "KEY_NOT_YET_VALID",
                "pubkey_hex": reg["pubkey_hex"],
                "key_status_at_ts": "NOT_YET_ACTIVE",
            }

        rev = next((e for e in self._events if e["kid"] == kid and e["event"] == "REVOKED"), None)
        if not rev:
            return {
                "status": "ACTIVE",
                "pubkey_hex": reg["pubkey_hex"],
                "key_status_at_ts": "ACTIVE",
                "compromise_ordering": "not_applicable",
            }

        rev_ts = int(rev["effective_ts"])
        if signing_ts >= rev_ts:
            return {
                "status": "KEY_REVOKED_AT_SIGNING_TIME",
                "pubkey_hex": reg["pubkey_hex"],
                "key_status_at_ts": "REVOKED",
                "revoked_at_ts": rev_ts,
                "revocation_reason": rev.get("reason", "REVOKED"),
            }

        # Firmado ANTES de la revocación: conserva validez histórica sin reescribir el pasado
        out: Dict[str, Any] = {
            "status": "ACTIVE_AT_SIGNING_TIME",
            "pubkey_hex": reg["pubkey_hex"],
            "key_status_at_ts": "ACTIVE_PRIOR_TO_REVOCATION",
            "later_revoked_at_ts": rev_ts,
        }
        if "claimed_compromise_ts" in rev:
            out["claimed_compromise_ts"] = rev["claimed_compromise_ts"]
            out["compromise_ordering"] = rev.get("compromise_ordering", "not checked")
            if rev.get("external_anchor_sha256"):
                out["external_anchor_sha256"] = rev["external_anchor_sha256"]
        return out

    def all_events(self) -> List[Dict[str, Any]]:
        return list(self._events)

def verify_message_with_key_history(
    message: str,
    key_history: KeyHistoryStore,
    expected_audience: Optional[str] = None,
    canonical_bytes: Optional[bytes] = None,
    seen_nonces: Optional[set] = None,
    nonce_store: Any = None,
    max_clock_skew: Optional[int] = None,
    now_ts: Optional[int] = None,
    historical_mode: bool = False,
) -> Dict[str, Any]:
    """
    Verifica un mensaje HEKT-NOVA evaluando la clave exactamente en su `ts` de firma:
      - Rechaza fail-closed si la clave aún no estaba activa o ya estaba revocada en `ts`.
      - Preserva la validez histórica de firmas emitidas antes de una revocación posterior,
        adjuntando la vista de historial de clave y el estado de anclaje (`compromise_ordering`).
    """
    hdr_part = message.splitlines()[0].split(" -> ", 1)[0]
    fields = dict(item.strip().split()[-1].split("=", 1) for item in hdr_part.split(" | ") if "=" in item)
    if "kid" not in fields or "ts" not in fields:
        res = verify_message(
            message,
            trusted_keys={},
            expected_audience=expected_audience,
            canonical_bytes=canonical_bytes,
            seen_nonces=seen_nonces,
            nonce_store=nonce_store,
            now_ts=0 if max_clock_skew is None else None,
            max_clock_skew=max_clock_skew or 300,
        )
        return {"status": res.status, "reason": res.reason, "key_history_view": None}

    kid = fields["kid"]
    try:
        signing_ts = int(fields["ts"])
    except ValueError:
        return {"status": "REJECTED", "reason": "INVALID_TIMESTAMP_FORMAT", "key_history_view": None}

    hist_eval = key_history.evaluate_key_at(kid, signing_ts)
    if hist_eval["status"] not in ("ACTIVE", "ACTIVE_AT_SIGNING_TIME"):
        return {
            "status": "REJECTED",
            "reason": hist_eval["status"],
            "key_history_view": hist_eval,
        }

    # Evaluar firma respecto al instante `signing_ts` (o ventana acotada si max_clock_skew se especifica)
    ver = verify_message(
        message,
        trusted_keys={kid: hist_eval["pubkey_hex"]},
        expected_audience=expected_audience,
        canonical_bytes=canonical_bytes,
        seen_nonces=seen_nonces,
        nonce_store=nonce_store,
        bundle_path="__key_history_isolated__.json",
        now_ts=signing_ts if historical_mode else now_ts,
        max_clock_skew=max_clock_skew if max_clock_skew is not None else 300,
    )
    return {
        "status": ver.status,
        "reason": ver.reason,
        "signing_ts": signing_ts,
        "key_history_view": hist_eval,
    }
