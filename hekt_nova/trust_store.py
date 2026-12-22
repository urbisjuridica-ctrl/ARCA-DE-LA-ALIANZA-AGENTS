import base64, json, time, urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set

class DynamicTrustBundle:
    """Cargador dinámico de claves Ed25519 con caché TTL, soporte JWKS/trust_bundle y revocación fail-closed."""

    def __init__(
        self,
        source: str | Path | Callable[[], Dict[str, Any]],
        ttl_seconds: int = 300,
        revoked_kids: Optional[Set[str]] = None,
    ):
        self.source = source
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.revoked_kids: Set[str] = set(revoked_kids or ())
        self._keys: Dict[str, str] = {}
        self._expires_at: float = 0.0

    @staticmethod
    def _parse_bundle(doc: Dict[str, Any]) -> tuple[Dict[str, str], Set[str]]:
        keys: Dict[str, str] = {}
        revoked: Set[str] = set(doc.get("revoked_kids", []) or [])
        raw_keys = doc.get("keys")
        if isinstance(raw_keys, dict):
            for kid, entry in raw_keys.items():
                if isinstance(entry, str):
                    keys[kid] = entry.lower()
                elif isinstance(entry, dict):
                    if entry.get("status", "active") != "active":
                        revoked.add(kid)
                    elif isinstance(entry.get("public_key_hex"), str):
                        keys[kid] = entry["public_key_hex"].lower()
        elif isinstance(raw_keys, list):
            for jwk in raw_keys:
                if not isinstance(jwk, dict):
                    continue
                kid = jwk.get("kid")
                if not isinstance(kid, str) or not kid:
                    continue
                if jwk.get("status", "active") != "active":
                    revoked.add(kid)
                    continue
                if jwk.get("kty") == "OKP" and jwk.get("crv") == "Ed25519" and isinstance(jwk.get("x"), str):
                    pad = "=" * (-len(jwk["x"]) % 4)
                    raw = base64.urlsafe_b64decode(jwk["x"] + pad)
                    if len(raw) == 32:
                        keys[kid] = raw.hex()
        return keys, revoked

    def refresh(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else now
        try:
            if callable(self.source):
                doc = self.source()
            else:
                s = str(self.source)
                if s.startswith(("http://", "https://")):
                    with urllib.request.urlopen(s, timeout=3.0) as resp:
                        doc = json.loads(resp.read().decode("utf-8"))
                else:
                    doc = json.loads(Path(s).read_text(encoding="utf-8"))
            parsed_keys, parsed_revoked = self._parse_bundle(doc)
            self._keys = parsed_keys
            self.revoked_kids.update(parsed_revoked)
            self._expires_at = t + self.ttl_seconds
            return True
        except Exception:
            return False

    def revoke(self, kid: str) -> None:
        self.revoked_kids.add(kid)
        self._keys.pop(kid, None)

    def get_public_key(self, kid: str, now: Optional[float] = None) -> Optional[str]:
        if not kid or kid in self.revoked_kids:
            return None
        t = time.time() if now is None else now
        if t >= self._expires_at or kid not in self._keys:
            self.refresh(now=t)
        if kid in self.revoked_kids:
            return None
        return self._keys.get(kid)
