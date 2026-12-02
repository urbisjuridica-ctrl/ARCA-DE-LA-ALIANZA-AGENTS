#!/usr/bin/env python3
"""
Quickstart limpio para HEKT-NOVA v3.0.4 (Claim vs. Check).
Nota: Este archivo es una herramienta de auditoría y verificación sintáctica/criptográfica;
no modifica pesos ni capas internas de ningún modelo de lenguaje.
"""
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_external_verifier import verify_message

def main() -> None:
    emitter = SignedAgentEmitter("quickstart_demo", key_id="demo-k1", audience="local-audit")
    body = '{"task": "verify_artifact", "status": "ok"}'
    signed = emitter.emit_verified(
        domain="AUD",
        action="VERIFY_TRACE",
        fields={"artifact": "SKILL.md", "refs": "VER,AUD"},
        body=body,
    )
    ver = verify_message(
        signed["message"],
        trusted_keys=emitter.trusted_keys,
        expected_audience="local-audit",
        seen_nonces=set(),
    )
    print("Header:", signed["message"].splitlines()[0])
    print("Verification status:", ver.status, "| Reason:", ver.reason)

if __name__ == "__main__":
    main()
