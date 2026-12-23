"""
Independent End-to-End Verifier for Ed25519-Signed HEKT-NOVA Envelopes + AER-1 (draft-26) Receipts.

Allows external auditors to verify from raw bytes:
  1. Exact Ed25519 signed preimage (header_line without `| sig=...`), subgroup & signature check.
  2. Canonical SHA-256 payload digest binding (`sha256=...` in header vs. canonical payload bytes).
  3. AER-1 draft-26 Table 1 receipt structural & cryptographic check (`output_hash` + `metadata_hash`).
"""
from __future__ import annotations

import base64
import hashlib
import re
from typing import Any, Dict

from hekt_nova.aer1_adapter import verify_aer1_draft26_receipt
from hekt_nova.crypto_signer import verify_header_signature

_SIG_FIELD_RE = re.compile(r"\s*\|\s*sig=([0-9a-fA-F]{128})\b")
_SHA_FIELD_RE = re.compile(r"\bsha256=([0-9a-fA-F]{64})\b")


def extract_ed25519_signing_preimage(header_line: str) -> bytes:
    """Returns the exact UTF-8 byte sequence signed by Ed25519 (header line with `| sig=<hex>` stripped)."""
    clean = header_line.strip().splitlines()[0].strip()
    preimage_str = _SIG_FIELD_RE.sub("", clean)
    return preimage_str.encode("utf-8")


def verify_signed_hekt_and_aer1(
    signed_hekt_message: str,
    pub_key_hex: str,
    aer1_receipt: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Fail-closed combined verification of:
      - Layer 1: Ed25519 signature over the exact HEKT-NOVA header preimage + payload SHA-256 binding.
      - Layer 2: AER-1 draft-26 Table 1 receipt (`output_hash` and `metadata_hash`).
    """
    if not isinstance(signed_hekt_message, str) or not signed_hekt_message.strip():
        return {"verified": False, "reason": "EMPTY_HEKT_MESSAGE"}

    normalized = signed_hekt_message.replace("\r\n", "\n")
    parts = normalized.split("\n", 1)
    header_line = parts[0].strip()
    body_text = parts[1] if len(parts) > 1 else ""

    sig_match = _SIG_FIELD_RE.search(header_line)
    if not sig_match:
        return {"verified": False, "reason": "HEADER_MISSING_ED25519_SIG"}
    sig_hex = sig_match.group(1).lower()

    preimage_bytes = extract_ed25519_signing_preimage(header_line)
    preimage_str = preimage_bytes.decode("utf-8")
    sig_ok = verify_header_signature(preimage_str, sig_hex, pub_key_hex)
    if not sig_ok:
        return {
            "verified": False,
            "reason": "ED25519_SIGNATURE_INVALID",
            "preimage_utf8": preimage_str,
            "preimage_sha256": f"sha256:{hashlib.sha256(preimage_bytes).hexdigest()}",
        }

    sha_match = _SHA_FIELD_RE.search(header_line)
    if not sha_match:
        return {"verified": False, "reason": "HEADER_MISSING_PAYLOAD_SHA256"}
    claimed_payload_sha256 = sha_match.group(1).lower()

    actual_payload_sha256 = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
    if claimed_payload_sha256 != actual_payload_sha256:
        return {
            "verified": False,
            "reason": "HEADER_PAYLOAD_SHA256_MISMATCH",
            "claimed_sha256": claimed_payload_sha256,
            "actual_sha256": actual_payload_sha256,
        }

    aer1_check = verify_aer1_draft26_receipt(aer1_receipt)
    if aer1_check.get("structural_verdict") != "pass":
        return {
            "verified": False,
            "reason": f"AER1_INVALID:{aer1_check.get('reason')}",
            "aer1_check": aer1_check,
        }

    decoded_receipt_bytes = base64.b64decode(aer1_receipt["canonical_bytes"], validate=True)
    receipt_payload_sha256 = hashlib.sha256(decoded_receipt_bytes).hexdigest()
    if receipt_payload_sha256 != actual_payload_sha256:
        return {
            "verified": False,
            "reason": "CROSS_LAYER_PAYLOAD_DIGEST_MISMATCH",
            "hekt_payload_sha256": actual_payload_sha256,
            "aer1_output_sha256": receipt_payload_sha256,
        }

    return {
        "verified": True,
        "reason": "ED25519_AND_AER1_VERIFIED",
        "preimage_utf8": preimage_str,
        "preimage_sha256": f"sha256:{hashlib.sha256(preimage_bytes).hexdigest()}",
        "payload_sha256": f"sha256:{actual_payload_sha256}",
        "aer1_metadata_hash": aer1_receipt["metadata_hash"],
        "aer1_structural_verdict": "pass",
    }

def main(argv=None) -> int:
    import argparse, json
    from pathlib import Path
    p = argparse.ArgumentParser(prog="hekt-verify-receipt")
    p.add_argument("--envelope")
    p.add_argument("--pubkey")
    p.add_argument("--receipt")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args(argv)
    if a.self_test:
        from hekt_nova.agent_runtime import SignedAgentEmitter
        from hekt_nova.aer1_adapter import to_aer1_draft26_receipt
        em = SignedAgentEmitter("hekt_cli_selftest", key_id="cli-k1", audience="cli-selftest")
        body = '{"case":"cli-selftest-01","decision":"block"}'
        s = em.emit_verified("AUD", "VERIFY_TRACE", {"case": "cli-selftest-01"}, body=body)
        r = to_aer1_draft26_receipt(body.encode("utf-8"), tool_name="hekt_cli_selftest", tool_version="3.0.7", tool_scope="cli-selftest", provenance_class="LOGGED BY AGENT")
        res = verify_signed_hekt_and_aer1(s["message"], em.public_key_hex, r)
        print(json.dumps(res, indent=2))
        return 0 if res.get("verified") is True else 1
    if not (a.envelope and a.pubkey and a.receipt):
        p.error("require --envelope, --pubkey, and --receipt (or --self-test)")
    res = verify_signed_hekt_and_aer1(Path(a.envelope).read_text("utf-8"), a.pubkey.strip(), json.loads(Path(a.receipt).read_text("utf-8")))
    print(json.dumps(res, indent=2))
    return 0 if res.get("verified") is True else 1
