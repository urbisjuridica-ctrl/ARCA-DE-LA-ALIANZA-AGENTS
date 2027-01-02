#!/usr/bin/env python3
import base64, hashlib, json, re, sys
from pathlib import Path

REQ = {"id","receipt_schema_version","created_at","tool","provenance_class","canonical_bytes","output_hash","verification_status","metadata_hash"}
STS = {"verified","verification failed","rejected with a reason","not checked","absent"}

def verify_aer1_standalone(r, trusted_anchor_digests=None):
    if not isinstance(r, dict) or REQ - set(r) or r.get("receipt_schema_version") != "0.4" or r.get("verification_status") not in STS:
        return {"structural_verdict": "fail", "reason": "INVALID_TABLE1_SCHEMA"}
    t = r.get("tool")
    if not isinstance(t, dict) or set(t) != {"name", "version", "scope"}:
        return {"structural_verdict": "fail", "reason": "INVALID_TOOL_OBJECT"}
    raw = base64.b64decode(r["canonical_bytes"], validate=True)
    if base64.b64encode(raw).decode("ascii") != r["canonical_bytes"]:
        return {"structural_verdict": "fail", "reason": "NON_CANONICAL_BASE64"}
    oh = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    if oh != r["output_hash"]:
        return {"structural_verdict": "fail", "reason": "OUTPUT_HASH_MISMATCH"}
    meta = json.dumps({k: r[k] for k in ("created_at","id","output_hash","provenance_class","receipt_schema_version","tool")}, sort_keys=True, separators=(",",":"), ensure_ascii=True).encode("utf-8")
    mh = f"sha256:{hashlib.sha256(meta).hexdigest()}"
    if mh != r["metadata_hash"]:
        return {"structural_verdict": "fail", "reason": "METADATA_HASH_MISMATCH"}
    anchors_status = "absent"
    raw_anchors = r.get("anchors")
    if raw_anchors is not None:
        if not isinstance(raw_anchors, list) or not raw_anchors or not all(
            isinstance(a, dict) and isinstance(a.get("type"), str) and a["type"].strip()
            and isinstance(a.get("digest"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", a["digest"])
            for a in raw_anchors
        ):
            return {"structural_verdict": "fail", "reason": "INVALID_ANCHOR_FORMAT"}
        anchors_status = "present"
        if trusted_anchor_digests and any(a["digest"] in trusted_anchor_digests for a in raw_anchors):
            anchors_status = "verified"
    return {"structural_verdict": "pass", "decoded_byte_len": len(raw), "metadata_byte_len": len(meta), "output_hash": oh, "metadata_hash": mh, "id_verdict": "unverified", "anchors": anchors_status}

if __name__ == "__main__":
    trusted = set(sys.argv[2:]) if len(sys.argv) > 2 else None
    res = verify_aer1_standalone(json.loads(Path(sys.argv[1]).read_text("utf-8")), trusted_anchor_digests=trusted)
    print(json.dumps(res, indent=2))
    raise SystemExit(0 if res["structural_verdict"] == "pass" else 1)
