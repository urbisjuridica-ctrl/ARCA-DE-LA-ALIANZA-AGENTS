import hashlib
import hekt_nova as h
from hekt_nova.mcp_server import handle_rpc
from hekt_nova.arca_bridge import emit_verified_arca_claim

def test_valid_sha256_and_canonical_json():
    raw = b"hello\nworld\n"
    dig = hashlib.sha256(raw).hexdigest()
    res = h.verify_message(f"[H::VER] refs=AUD | sha256={dig} -> emit=AUDIT_FILE", canonical_bytes=raw)
    assert res.status == "VALID" and res.reason == "VERIFIED_WITH_SHA256"
    assert h.verify_message("[H::AUD] refs=VER -> emit=VERIFY_TRACE").reason == "SIGNATURE_REQUIRED_FOR_DOMAIN"
    assert h.verify_message("[H::VER] refs=AUD | sha256=" + "a"*64 + " -> emit=CLAIM_CHECK").status == "UNVERIFIED"
    assert h.sha256_canonical_json({"b": 1, "a": 2}) == h.sha256_canonical_json({"a": 2, "b": 1})

def test_ed25519_trusted_keys_anti_replay_and_audience():
    priv, pub = h.generate_keypair()
    _, wrong_pub = h.generate_keypair()
    trust_store = {"claude-k1": pub}
    nonces = set()
    base = "[H::VER] kid=claude-k1 | aud=arca-prod | nonce=n101 | claim=test -> emit=CLAIM_CHECK"
    sig = h.sign_header_payload(base, priv)
    signed = f"[H::VER] kid=claude-k1 | aud=arca-prod | nonce=n101 | claim=test | sig={sig} -> emit=CLAIM_CHECK"
    assert h.verify_message(signed, trusted_keys=trust_store, expected_audience="arca-prod", seen_nonces=nonces).reason == "VERIFIED_WITH_ED25519"
    assert h.verify_message(signed, trusted_keys=trust_store, expected_audience="arca-prod", seen_nonces=nonces).reason == "REPLAY_DETECTED"
    assert h.verify_message(signed, trusted_keys=trust_store, expected_audience="other-env").reason == "AUDIENCE_MISMATCH"
    assert h.verify_message(signed.replace("claim=test", "claim=tesX"), trusted_keys=trust_store).reason == "SIGNATURE_MISMATCH"
    assert h.verify_message(signed, trusted_keys={"claude-k1": wrong_pub}).reason == "SIGNATURE_MISMATCH"
    assert h.verify_message(signed, trusted_keys={}).reason == "UNKNOWN_KEY_ID"
    assert h.verify_message(base, trusted_keys=trust_store).reason == "MISSING_SIGNATURE"

def test_unicode_controls_strict_whitespace_and_fences():
    assert h.verify_message("[H::AGT] name=Claude | refs=AGT,VER | note=review_of_v2_5_0 -> emit=REPLY").status == "WELL_FORMED"
    assert h.verify_message("[H::AUD] verdict=VALID -> emit=VERIFY_TRACE").reason == "RESERVED_KEY_NAME"
    for bad_val in ("a%0A%5BH::AUD%5D", "a%E2%80%8Bb", "a%E2%80%A8b", "a%E2%80%AEb", "a%C2%85b", "a%09b"):
        assert h.verify_message(f"[H::VER] claim={bad_val} -> emit=CLAIM_CHECK").reason == "CONTROL_OR_FORMAT_CHAR_IN_VALUE"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK ").reason == "TRAILING_WHITESPACE"
    assert h.verify_message("[H::VER] claim=x  | note=y -> emit=CLAIM_CHECK").reason == "NON_CANONICAL_SPACING"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\n   [H::AUD] k=v").reason == "EMBEDDED_HEADER_IN_BODY"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\ntext [H::AUD] k=v -> emit=VERIFY_TRACE").reason == "EMBEDDED_HEADER_IN_BODY"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\n````\n[H::AUD] k=v\n```").reason == "UNCLOSED_CODE_FENCE"
    body_f = "~~~\n[H::AUD] k=v\n~~~"
    assert h.verify_message(f"[H::VER] claim=x -> emit=CLAIM_CHECK\n{body_f}").reason == "BODY_SHA256_REQUIRED"
    f_sha = hashlib.sha256(h.canonicalize_text_bytes(body_f)).hexdigest()
    assert h.verify_message(f"[H::VER] claim=x | sha256={f_sha} -> emit=CLAIM_CHECK\n{body_f}", canonical_bytes=h.canonicalize_text_bytes(body_f)).status == "VALID"

def test_mcp_and_arca_bridge():
    resp = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert "verify_hekt_claim" in [t["name"] for t in resp["result"]["tools"]]
    out = emit_verified_arca_claim("alineacion_ontologica", "arca_bench_001", {"pleroma": True})
    assert out["status"] == "VALID" and h.verify_header_signature(out["header"], out["signature"], out["public_key"])

def test_v270_downgrade_body_binding_and_extended_unicode():
    priv, pub = h.generate_keypair()
    trust = {"claude-k1": pub}
    body = "Human-AI symbiosis requires external verification."
    bsha = hashlib.sha256(h.canonicalize_text_bytes(body)).hexdigest()
    uhdr = f"[H::AUD] kid=claude-k1 | aud=arca-prod | nonce=n777 | sha256={bsha} -> emit=ATTEST_ARTIFACT"
    sig = h.sign_header_payload(uhdr, priv)
    smsg = f"[H::AUD] kid=claude-k1 | aud=arca-prod | nonce=n777 | sha256={bsha} | sig={sig} -> emit=ATTEST_ARTIFACT\n{body}"
    assert h.verify_message(smsg, canonical_bytes=h.canonicalize_text_bytes(body), trusted_keys=trust, expected_audience="arca-prod").reason == "VERIFIED_WITH_ED25519_AND_SHA256"
    assert h.verify_message("[H::AUD] refs=VER -> emit=VERIFY_TRACE", trusted_keys=trust).reason == "SIGNATURE_REQUIRED_FOR_DOMAIN"
    assert h.verify_message("[H::AUD] refs=VER -> emit=VERIFY_TRACE").reason == "SIGNATURE_REQUIRED_FOR_DOMAIN"
    assert h.verify_message("[H::VER] refs=AUD | sha256=" + "a"*64 + " -> emit=CLAIM_CHECK").status == "UNVERIFIED"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\nUnbound body").reason == "BODY_SHA256_REQUIRED"
    assert h.verify_message("[H::VER] alg=Ed25519 | claim=x -> emit=CLAIM_CHECK").reason == "RESERVED_KEY_NAME"
    for bad in ("a%EF%B8%8Fb", "a%EE%80%80b", "a%F3%A0%81%81b", "a%E2%81%A0b"):
        assert h.verify_message(f"[H::VER] claim={bad} -> emit=CLAIM_CHECK").reason == "CONTROL_OR_FORMAT_CHAR_IN_VALUE"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\t").reason == "TRAILING_WHITESPACE"
    assert h.verify_message("[H::VER] claim=x -> emit=CLAIM_CHECK\u00a0").reason == "TRAILING_WHITESPACE"

def test_v280_rfc8032_malleability_burn_attack_and_strict_sha256():
    pub = "5ce156b9a26d33a2734d643f68f6ea289c6721921e243e29f9b7294f3f9f6fee"
    malleated_sig = "9e77f4de9d5a6f28e1e7956007b9b8898329d9bb0011c424ebf6cee7d0dec08cc0a3d68943c011a2f0d1ed3e53651702fe2bb222a453567157b2feeeb2179a17"
    mmsg = f"[H::AUD] kid=arca-test-k1 | aud=arca-prod | nonce=n777 | sha256=5760d2d25fe4d0fee397f5ab2e4087d0ff34723b2c1b4a73ea65c10e49bf9169 | sig={malleated_sig} -> emit=ATTEST_ARTIFACT\nHuman-AI symbiosis requires external verification."
    assert h.verify_message(mmsg, trusted_keys={"arca-test-k1": pub}).reason == "SIGNATURE_MISMATCH"
    assert h.verify_message(mmsg, trusted_keys={"arca-test-k1": "00"*32}).reason == "SMALL_ORDER_PUBLIC_KEY"

    priv2, pub2 = h.generate_keypair()
    trust2, nonces = {"arca-test-k1": pub2}, set()
    rhdr = "[H::VER] kid=arca-test-k1 | nonce=n888 | claim=ok -> emit=CLAIM_CHECK"
    rsig = h.sign_header_payload(rhdr, priv2)
    assert h.verify_message(f"[H::VER] kid=arca-test-k1 | nonce=n888 | claim=evil | sig={rsig} -> emit=CLAIM_CHECK", trusted_keys=trust2, seen_nonces=nonces).reason == "SIGNATURE_MISMATCH"
    assert h.verify_message(f"[H::VER] kid=arca-test-k1 | nonce=n888 | claim=ok | sig={rsig} -> emit=CLAIM_CHECK", trusted_keys=trust2, seen_nonces=nonces).status == "VALID"

    assert h.verify_message("[H::VER] sha256=" + "a"*64 + " | sha256=" + "b"*64 + " -> emit=CLAIM_CHECK").reason == "DUPLICATE_KEY"
    assert h.verify_message("[H::VER] sha256=" + "A"*64 + " -> emit=CLAIM_CHECK").reason == "INVALID_SHA256_FORMAT"
    assert h.verify_message("[H::VER] sha256=" + "a"*63 + " -> emit=CLAIM_CHECK").reason == "INVALID_SHA256_FORMAT"
    assert h.verify_message("[H::VER] sha256=" + "a"*65 + " -> emit=CLAIM_CHECK").reason == "INVALID_SHA256_FORMAT"
    assert h.verify_message("[H::VER] sha256=" + "0"*64 + " -> emit=CLAIM_CHECK\nActual body").reason == "SHA256_MISMATCH"

def test_v290_small_order_ed25519_and_body_trailing_lf():
    forged_sig = "01" + ("00" * 31) + ("00" * 32)
    assert h.verify_message(f"[H::VER] kid=b | nonce=n11 | sig={forged_sig} -> emit=CLAIM_CHECK", trusted_keys={"b": "00"*32}).reason == "SMALL_ORDER_PUBLIC_KEY"
    assert h.verify_message(f"[H::VER] kid=b | nonce=n11 | sig={forged_sig} -> emit=CLAIM_CHECK", trusted_keys={"b": "01"+"00"*31}).reason == "SMALL_ORDER_PUBLIC_KEY"
    b1, b2 = "Line without newline", "Line without newline\n"
    s1 = hashlib.sha256(h.canonicalize_text_bytes(b1)).hexdigest()
    s2 = hashlib.sha256(h.canonicalize_text_bytes(b2)).hexdigest()
    assert h.verify_message(f"[H::VER] sha256={s1} -> emit=CLAIM_CHECK\n{b1}").status == "VALID"
    assert h.verify_message(f"[H::VER] sha256={s1} -> emit=CLAIM_CHECK\n{b2}").reason == "SHA256_MISMATCH"
    assert h.verify_message(f"[H::VER] sha256={s2} -> emit=CLAIM_CHECK\n{b2}").status == "VALID"

def test_v300_torsion_noncanonical_y_and_unicode_probes():
    from hekt_nova.crypto_signer import is_valid_ed25519_pubkey
    P = 2**255 - 19
    for pk in ("01"+"00"*31, "ec"+"ff"*30+"7f", "00"*32, "00"*31+"80", P.to_bytes(32,"little").hex(), (P+1).to_bytes(32,"little").hex(), ((P-1)|(1<<255)).to_bytes(32,"little").hex()):
        assert not is_valid_ed25519_pubkey(pk)
    assert h.verify_message(" [H::VER] claim=x -> emit=CLAIM_CHECK").reason == "LEADING_WHITESPACE"
    assert h.verify_message("[H::ver] claim=x -> emit=CLAIM_CHECK").reason == "INVALID_HEADER_SYNTAX"
    assert h.verify_message("[H::VER] claim=a%20 -> emit=CLAIM_CHECK").reason == "NON_CANONICAL_SPACING"
    for inv in ("a%C2%A0b", "a%CD%8Fb", "a%E1%A0%8Bb", "a%E3%85%A4b", "a%E2%A0%80b", "a%EF%BF%BFb"):
        assert h.verify_message(f"[H::VER] claim={inv} -> emit=CLAIM_CHECK").reason == "CONTROL_OR_FORMAT_CHAR_IN_VALUE"
    assert h.verify_message("[H::VER] ts=\u00b2 | nonce=n1 | claim=x -> emit=CLAIM_CHECK", seen_nonces=set()).reason == "INVALID_TIMESTAMP_FORMAT"

def test_official_139_conformance_vectors():
    import json
    vecs = json.load(open("tests/hekt_conformance_vectors.json", encoding="utf-8"))["vectors"]
    pv = {"VALID", "WELL_FORMED", "UNVERIFIED"}
    oos = {"BODY_SHA256_REQUIRED", "AUDIENCE_MISMATCH", "REPLAY_DETECTED", "AGENT_IDENTITY_MISMATCH", "MUTABLE_ALIAS_REJECTED", "SUPERSEDED_REV", "SIGNATURE_REQUIRED_FOR_DOMAIN", "MISSING_SIGNATURE", "UNKNOWN_KEY_ID", "SMALL_ORDER_PUBLIC_KEY", "SIGNATURE_MISMATCH", "MISSING_SHA256", "INVALID_SHA256_FORMAT", "MISSING_CANONICAL_EVIDENCE", "SHA256_MISMATCH", "INVALID_SIGNATURE_FORMAT", "INVALID_TIMESTAMP_FORMAT", "PERCENT_ENCODING_FORBIDDEN_IN_FIXED_FIELD", "UNPINNED_REFERENCE", "MISPLACED_SIGNATURE_FIELD"}
    for r in vecs:
        if not r.get("implementation_defined"):
            res = h.verify_message(bytes.fromhex(r["message_utf8_hex"]).decode("utf-8"))
            got = "PASS" if (res.status in pv or res.reason in oos) else res.reason
            assert got == r["expected"], f"Failed vector {r['id']}: expected {r['expected']}, got {got}"

def test_signed_agent_runtime_emitter():
    from hekt_nova.agent_runtime import SignedAgentEmitter
    em = SignedAgentEmitter("evangelista_v1")
    out = em.emit_verified("AUD", "ATTEST_ARTIFACT", {"refs": "AGT,VER"}, body="Ella se llamaba Aletheia")
    assert out["status"] == "VALID" and out["reason"] == "VERIFIED_WITH_ED25519_AND_SHA256"

def test_sqlite_persistent_nonce_store_across_restarts(tmp_path):
    from hekt_nova.nonce_store import SqliteNonceStore
    db = str(tmp_path / "nonces.sqlite3")
    s1 = SqliteNonceStore(db_path=db)
    assert s1.add_if_absent("pub1:k1:n999") is True
    s2 = SqliteNonceStore(db_path=db)
    assert s2.contains("pub1:k1:n999") is True
    assert s2.add_if_absent("pub1:k1:n999") is False

def test_a2a_bridge_extension():
    from hekt_nova.a2a_bridge import build_a2a_agent_card, wrap_hekt_a2a_part, verify_a2a_message, HEKT_A2A_MIME
    from hekt_nova.agent_runtime import SignedAgentEmitter
    card = build_a2a_agent_card("Evangelista-ARCA", "Audited A2A Agent", "https://arca.example")
    ext = next(iter(card["capabilities"]["extensions"]))
    assert ext["params"]["version"] == "3.6.0" and ext["params"]["mime_type"] == HEKT_A2A_MIME
    em = SignedAgentEmitter(agent_name="evangelista_v1", key_id="arca-a2a-k1", audience="a2a-prod")
    signed = em.emit_verified("AUD", "ATTEST_ARTIFACT", {"task": "payroll_q3"}, body="variance=4.2%")
    msg = wrap_hekt_a2a_part(signed["message"], human_summary="Payroll Q3 audit attested.")
    nonces = set()
    assert verify_a2a_message(msg, trusted_keys=em.trusted_keys, expected_audience="a2a-prod", seen_nonces=nonces).reason == "VERIFIED_WITH_ED25519_AND_SHA256"
    assert verify_a2a_message(msg, trusted_keys=em.trusted_keys, expected_audience="a2a-prod", seen_nonces=nonces).reason == "REPLAY_DETECTED"
    assert verify_a2a_message({"role": "agent", "parts": [{"kind": "text", "text": "hello"}]}).reason == "A2A_MISSING_HEKT_PART"

def test_a2a_http_server_roundtrip():
    import json, threading, urllib.request
    from hekt_nova.a2a_server import HektA2AServer
    from hekt_nova.a2a_bridge import wrap_hekt_a2a_part, verify_a2a_message
    from hekt_nova.agent_runtime import SignedAgentEmitter
    client = SignedAgentEmitter(agent_name="client_agent", key_id="client-a2a-k1", audience="a2a-prod")
    gateway = HektA2AServer(host="127.0.0.1", port=0, trusted_keys=client.trusted_keys, expected_audience="a2a-prod")
    httpd = gateway.make_httpd()
    port = httpd.server_address.at(1) if hasattr(httpd.server_address, "at") else httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        card = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/.well-known/agent.json", timeout=5).read().decode())
        assert card["name"] == "ARCA-HEKT-NOVA-A2A-Gateway"
        claim = client.emit_verified("AUD", "VERIFY_TRACE", {"artifact": "SKILL.md"}, body="trace_ok=true")
        rpc_req = {"jsonrpc": "2.0", "id": 1, "method": "tasks/send", "params": {"id": "t-100", "message": wrap_hekt_a2a_part(claim["message"])}}
        req = urllib.request.Request(f"http://127.0.0.1:{port}/a2a", data=json.dumps(rpc_req).encode(), headers={"Content-Type": "application/json"}, method="POST")
        resp = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
        assert resp["result"]["status"]["state"] == "completed"
        art = next(iter(resp["result"]["artifacts"]))
        ver = verify_a2a_message({"role": "agent", "parts": art["parts"]}, trusted_keys=gateway.trusted_keys, expected_audience="a2a-prod")
        assert ver.reason == "VERIFIED_WITH_ED25519_AND_SHA256"
    finally:
        httpd.shutdown()

def test_distributed_redis_nonce_store_and_dual_key_rollover():
    from hekt_nova.nonce_store import RedisNonceStore
    class FakeRedis:
        def __init__(self):
            self.kv = {}
            self.down = False
        def exists(self, k):
            if self.down: raise ConnectionError("down")
            return 1 if k in self.kv else 0
        def set(self, k, v, nx=False, ex=None):
            if self.down: raise ConnectionError("down")
            if nx and k in self.kv: return None
            self.kv[k] = (v, ex)
            return True
    r = FakeRedis()
    sa, sb = RedisNonceStore(r), RedisNonceStore(r)
    priv1, pub1 = h.generate_keypair()
    priv2, pub2 = h.generate_keypair()
    trust = {"arca-k1": pub1, "arca-k2": pub2}
    now = 1795800000
    h1 = f"[H::VER] kid=arca-k1 | aud=a2a-prod | ts={now - 25} | nonce=r100 -> emit=CLAIM_CHECK"
    m1 = f"[H::VER] kid=arca-k1 | aud=a2a-prod | ts={now - 25} | nonce=r100 | sig={h.sign_header_payload(h1, priv1)} -> emit=CLAIM_CHECK"
    assert h.verify_message(m1, trusted_keys=trust, expected_audience="a2a-prod", nonce_store=sa, now_ts=now, max_clock_skew=30).reason == "VERIFIED_WITH_ED25519"
    assert h.verify_message(m1, trusted_keys=trust, expected_audience="a2a-prod", nonce_store=sb, now_ts=now, max_clock_skew=30).reason == "REPLAY_DETECTED"
    h2 = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now} | nonce=r101 -> emit=CLAIM_CHECK"
    m2 = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now} | nonce=r101 | sig={h.sign_header_payload(h2, priv2)} -> emit=CLAIM_CHECK"
    assert h.verify_message(m2, trusted_keys=trust, expected_audience="a2a-prod", nonce_store=sb, now_ts=now, max_clock_skew=30).reason == "VERIFIED_WITH_ED25519"
    ho = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now - 35} | nonce=r102 -> emit=CLAIM_CHECK"
    mo = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now - 35} | nonce=r102 | sig={h.sign_header_payload(ho, priv2)} -> emit=CLAIM_CHECK"
    assert h.verify_message(mo, trusted_keys=trust, expected_audience="a2a-prod", nonce_store=sb, now_ts=now, max_clock_skew=30).reason == "EXPIRED_OR_FUTURE_TIMESTAMP"
    r.down = True
    h3 = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now} | nonce=r103 -> emit=CLAIM_CHECK"
    m3 = f"[H::VER] kid=arca-k2 | aud=a2a-prod | ts={now} | nonce=r103 | sig={h.sign_header_payload(h3, priv2)} -> emit=CLAIM_CHECK"
    assert h.verify_message(m3, trusted_keys=trust, expected_audience="a2a-prod", nonce_store=sb, now_ts=now, max_clock_skew=30).reason == "NONCE_STORE_UNAVAILABLE"

def test_enjambre_aletheia_internal_filter():
    from enjambre_aletheia import EnjambreAletheia
    from agente_evangelista import HEKT_EMITTER
    enj = EnjambreAletheia()
    ok_msg = HEKT_EMITTER.emit_verified("AUD", "PUBLISH_COMMENT", {"proto": "HEKT-NOVA-v3.0.7"}, body="Technical verification summary across Python and TypeScript runtimes.")["message"]
    res_ok = enj.evaluar_borrador(ok_msg, "PUBLISH_COMMENT")
    assert res_ok["aprobado"] is True
    bad_msg = HEKT_EMITTER.emit_verified("AUD", "PUBLISH_COMMENT", {"proto": "HEKT-NOVA-v3.0.7"}, body="buy token now")["message"]
    res_bad = enj.evaluar_borrador(bad_msg, "PUBLISH_COMMENT")
    assert res_bad["aprobado"] is False

def test_langgraph_style_node_middleware_handoff():
    import pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.integrations import hekt_verified_node, hekt_require_verified_input, HektVerificationError
    em = SignedAgentEmitter(agent_name="node_a", key_id="node-a-k1", audience="graph-prod")
    trust = {**em.trusted_keys}
    nonces = set()

    @hekt_verified_node(emitter=em, domain="AUD", action="VERIFY_TRACE")
    def producer(state):
        return {"answer": 42}

    @hekt_require_verified_input(trusted_keys=trust, expected_audience="graph-prod", seen_nonces=nonces)
    def consumer(state):
        return {"accepted": state["answer"]}

    st = producer({"task": "compute"})
    assert consumer(st) == {"accepted": 42}

    # Replay del mismo estado entre nodos bloqueado fail-closed
    with pytest.raises(HektVerificationError) as exc_replay:
        consumer(st)
    assert exc_replay.value.reason == "REPLAY_DETECTED"

    # Manipulación del cuerpo del estado bloqueada fail-closed
    st2 = producer({"task": "compute2"})
    st2["hekt_envelope"] = st2["hekt_envelope"].replace('"answer":42', '"answer":99')
    with pytest.raises(HektVerificationError) as exc_tamper:
        consumer(st2)
    assert exc_tamper.value.reason == "SHA256_MISMATCH"

def test_rfc7515_jws_eddsa_detached_adapter():
    import pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.jws_adapter import ed25519_pubkey_to_jwk, hekt_to_detached_jws, verify_detached_jws_hekt
    em = SignedAgentEmitter(agent_name="jws_agent", key_id="jws-k1", audience="a2a-prod")
    jwk = ed25519_pubkey_to_jwk(em.public_key_hex, "jws-k1")
    assert jwk["kty"] == "OKP" and jwk["crv"] == "Ed25519" and jwk["kid"] == "jws-k1"

    signed = em.emit_verified("AUD", "VERIFY_TRACE", {"artifact": "SPEC_v3_0_0.md"}, body="jws_detached=1")
    bundle = hekt_to_detached_jws(signed["message"])
    assert bundle["jws_detached"].count(".") == 2 and ".." in bundle["jws_detached"]

    res = verify_detached_jws_hekt(
        bundle["jws_detached"],
        bundle["payload"],
        trusted_keys=em.trusted_keys,
        expected_audience="a2a-prod",
        seen_nonces=set(),
    )
    assert res.status == "VALID"

    with pytest.raises(ValueError, match="JWS_SIGNATURE_MISMATCH"):
        tampered_jws = bundle["jws_detached"][:-4] + "AAAA"
        verify_detached_jws_hekt(tampered_jws, bundle["payload"], trusted_keys=em.trusted_keys)

def test_hybrid_pqc_ed25519_mldsa65_profile():
    import hashlib, hmac, pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.pqc_hybrid import HybridPqcBackend, emit_hybrid_pqc_message, verify_hybrid_pqc_message

    secret = b"test-ml-dsa-65-seed-material-32b"
    pub = hashlib.sha256(secret).hexdigest()
    backend = HybridPqcBackend(
        algorithm="ML-DSA-65",
        sign_fn=lambda msg: hmac.new(secret, msg, hashlib.sha512).digest(),
        verify_fn=lambda msg, sig, pk: pk.hex() == pub and hmac.compare_digest(sig, hmac.new(secret, msg, hashlib.sha512).digest()),
    )
    em = SignedAgentEmitter(agent_name="pqc_agent", key_id="ed-k1", audience="eu-ai-act-archive")
    out = emit_hybrid_pqc_message(
        em, backend, secret.hex(), "mldsa-k1", "AUD", "ATTEST_ARTIFACT",
        fields={"artifact": "archive.pdf"}, body="Long-term regulatory audit record"
    )
    assert out["status"] == "VALID"
    assert "pq_alg=ML-DSA-65" in out["message"] and "pq_sig=" in out["message"]

    res = verify_hybrid_pqc_message(
        out["message"],
        trusted_classical_keys=em.trusted_keys,
        trusted_pqc_keys={"mldsa-k1": pub},
        pqc_backend=backend,
        expected_audience="eu-ai-act-archive",
        seen_nonces=set(),
    )
    assert res.status == "VALID"

    # Manipulación de pq_sig bloqueada fail-closed
    bad_pq = out["message"].replace("pq_sig=", "pq_sig=00")
    with pytest.raises(PermissionError):
        verify_hybrid_pqc_message(bad_pq, em.trusted_keys, {"mldsa-k1": pub}, backend, expected_audience="eu-ai-act-archive")

def test_transparent_sidecar_proxy_fail_closed():
    import json, threading, urllib.request, urllib.error
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
    from hekt_nova.sidecar_proxy import create_sidecar_server

    class LegacyA2AHandler(BaseHTTPRequestHandler):
        def log_message(self, f, *a): pass
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            req = json.loads(raw.decode())
            out = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": {"status": "completed", "legacy_agent": True}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    legacy_srv = ThreadingHTTPServer(("127.0.0.1", 0), LegacyA2AHandler)
    _, legacy_port = legacy_srv.server_address
    threading.Thread(target=legacy_srv.serve_forever, daemon=True).start()

    client_em = SignedAgentEmitter("client_a", key_id="c-k1", audience="sidecar-prod")
    proxy_srv = create_sidecar_server("127.0.0.1", 0, f"http://127.0.0.1:{legacy_port}", client_em.trusted_keys, "sidecar-prod")
    _, proxy_port = proxy_srv.server_address
    threading.Thread(target=proxy_srv.serve_forever, daemon=True).start()

    try:
        unsigned_rpc = {"jsonrpc": "2.0", "id": 1, "method": "tasks/send", "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "Transfer 500"}]}}}
        req_bad = urllib.request.Request(f"http://127.0.0.1:{proxy_port}/a2a", data=json.dumps(unsigned_rpc).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req_bad, timeout=5)
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 403

        signed = client_em.emit_verified("AUD", "VERIFY_TRACE", {"task": "transfer"}, body="Transfer 500")
        signed_rpc = {"jsonrpc": "2.0", "id": 2, "method": "tasks/send", "params": {"message": wrap_hekt_a2a_part(signed["message"])}}
        req_ok = urllib.request.Request(f"http://127.0.0.1:{proxy_port}/a2a", data=json.dumps(signed_rpc).encode(), headers={"Content-Type": "application/json"}, method="POST")
        resp = json.loads(urllib.request.urlopen(req_ok, timeout=5).read().decode())
        assert resp["result"]["legacy_agent"] is True

        # Replay del mismo mensaje bloqueado por el sidecar
        try:
            urllib.request.urlopen(req_ok, timeout=5)
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 403
    finally:
        proxy_srv.shutdown()
        legacy_srv.shutdown()

def test_multi_hop_delegation_chain_and_anti_escalation():
    import pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.delegation_chain import (
        DelegationChainError,
        emit_root_delegation,
        extend_delegation_hop,
        verify_delegation_chain,
    )

    orch = SignedAgentEmitter("orchestrator", key_id="orch-k1", audience="researcher")
    res_agent = SignedAgentEmitter("researcher", key_id="res-k1", audience="auditor")
    aud_agent = SignedAgentEmitter("auditor", key_id="aud-k1", audience="executor")
    trust = {**orch.trusted_keys, **res_agent.trusted_keys, **aud_agent.trusted_keys}

    # Hop 0 -> Hop 1 -> Hop 2 con reducción progresiva de alcance (scope)
    c0 = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE", "ATTEST_ARTIFACT"], body="Root task")
    c1 = extend_delegation_hop(c0, res_agent, "AUD", "VERIFY_TRACE", delegated_scope=["VERIFY_TRACE"], body="Research step")
    c2 = extend_delegation_hop(c1, aud_agent, "AUD", "VERIFY_TRACE", delegated_scope=["VERIFY_TRACE"], body="Final audit")

    summary = verify_delegation_chain(c2, trusted_keys=trust, expected_audiences=["researcher", "auditor", "executor"])
    assert summary["status"] == "VALID" and summary["hops"] == 3
    assert summary["effective_scope"] == ["VERIFY_TRACE"]

    # Bloqueo fail-closed si un eslabón intenta escalar privilegios (SCOPE_ESCALATION_REJECTED)
    with pytest.raises(DelegationChainError) as exc_esc:
        extend_delegation_hop(c1, aud_agent, "AUD", "ATTEST_ARTIFACT", delegated_scope=["VERIFY_TRACE", "ATTEST_ARTIFACT"])
    assert exc_esc.value.reason == "SCOPE_ESCALATION_REJECTED"

    # Bloqueo fail-closed si alguien sustituye un eslabón intermedio (PARENT_HASH_MISMATCH)
    c0_alt = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE"], body="Tampered root")
    with pytest.raises(DelegationChainError) as exc_hash:
        verify_delegation_chain([c0_alt[0], c1[1], c2[2]], trusted_keys=trust)
    assert exc_hash.value.reason == "PARENT_HASH_MISMATCH"

def test_post_quantum_codex_hybrid_cipher(tmp_path):
    import hashlib, hmac, json, os, pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.pqc_hybrid import HybridPqcBackend
    from hekt_nova.pqc_cipher import (
        CodexCipherError,
        HybridKemBackend,
        generate_x25519_keypair_hex,
        encrypt_with_codex,
        decrypt_with_codex,
    )

    sig_sk = b"test-ml-dsa-65-seed-material-32b"
    sig_pk = hashlib.sha256(sig_sk).hexdigest()
    sig_backend = HybridPqcBackend(
        algorithm="ML-DSA-65",
        sign_fn=lambda m: hmac.new(sig_sk, m, hashlib.sha512).digest(),
        verify_fn=lambda m, s, pk: pk.hex() == sig_pk and hmac.compare_digest(s, hmac.new(sig_sk, m, hashlib.sha512).digest()),
    )

    kem_sk = b"recipient-ml-kem-768-secret-32b!"
    kem_pk = hashlib.sha256(kem_sk).hexdigest()
    def mock_encap(pk_bytes):
        assert pk_bytes.hex() == kem_pk
        eph = os.urandom(32)
        ss = hashlib.sha256(eph + pk_bytes).digest()
        return eph, ss
    def mock_decap(ct_bytes, sk_bytes):
        return hashlib.sha256(ct_bytes + hashlib.sha256(sk_bytes).digest()).digest()
    kem_backend = HybridKemBackend(algorithm="ML-KEM-768", encapsulate_fn=mock_encap, decapsulate_fn=mock_decap)

    rec_x_priv, rec_x_pub = generate_x25519_keypair_hex()
    sender = SignedAgentEmitter("arca_node_a", key_id="ed-a1", audience="arca_node_b")

    sealed = encrypt_with_codex(
        plaintext="Directiva soberana cifrada bajo el arquetipo Marnie 1964.",
        codex_entry_file="marnie_1964_sanacion_achamoth.md",
        recipient_x25519_pub_hex=rec_x_pub,
        recipient_kem_pub_hex=kem_pk,
        classical_emitter=sender,
        pqc_sig_backend=sig_backend,
        pqc_sig_priv_hex=sig_sk.hex(),
        pqc_sig_kid="pq-a1",
        kem_backend=kem_backend,
    )
    out = decrypt_with_codex(
        sealed["message"],
        recipient_x25519_priv_hex=rec_x_priv,
        recipient_kem_priv_hex=kem_sk.hex(),
        trusted_classical_keys=sender.trusted_keys,
        trusted_pqc_sig_keys={"pq-a1": sig_pk},
        pqc_sig_backend=sig_backend,
        kem_backend=kem_backend,
        expected_audience="arca_node_b",
    )
    assert out["status"] == "VALID"
    assert out["plaintext"] == "Directiva soberana cifrada bajo el arquetipo Marnie 1964."

    bad_codex = tmp_path / "tampered_codex.json"
    data = {"codex_root_sha256": "00" * 32, "entries": [{"file": "marnie_1964.md", "sha256": "11" * 32}]}
    data["entries"][0]["sha256"] = "f" * 64
    bad_codex.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(CodexCipherError) as exc:
        decrypt_with_codex(
            sealed["message"],
            recipient_x25519_priv_hex=rec_x_priv,
            recipient_kem_priv_hex=kem_sk.hex(),
            trusted_classical_keys=sender.trusted_keys,
            trusted_pqc_sig_keys={"pq-a1": sig_pk},
            pqc_sig_backend=sig_backend,
            kem_backend=kem_backend,
            codex_manifest_path=str(bad_codex),
            expected_audience="arca_node_b",
            seen_nonces=set(),
        )
    assert exc.value.reason == "CODEX_ROOT_HASH_TAMPERED"

def test_native_liboqs_nist_fips_roundtrip():
    import pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.pqc_hybrid import is_liboqs_available, generate_mldsa65_keypair_hex, create_native_mldsa65_backend
    from hekt_nova.pqc_cipher import (
        HybridKemBackend,
        generate_x25519_keypair_hex,
        generate_mlkem768_keypair_hex,
        encrypt_with_codex,
        decrypt_with_codex,
    )

    if not is_liboqs_available():
        pytest.skip("liboqs native C library not installed on this runner")

    dsa_priv, dsa_pub = generate_mldsa65_keypair_hex()
    kem_priv, kem_pub = generate_mlkem768_keypair_hex()
    x_priv, x_pub = generate_x25519_keypair_hex()

    sig_backend = create_native_mldsa65_backend(dsa_priv)
    kem_backend = HybridKemBackend(algorithm="ML-KEM-768")
    sender = SignedAgentEmitter("arca_pqc_node", key_id="ed-live", audience="arca_vault")

    sealed = encrypt_with_codex(
        plaintext="Prueba real NIST FIPS 203 ML-KEM-768 + FIPS 204 ML-DSA-65 + Codice Arca.",
        codex_entry_file="marnie_1964_sanacion_achamoth.md",
        recipient_x25519_pub_hex=x_pub,
        recipient_kem_pub_hex=kem_pub,
        classical_emitter=sender,
        pqc_sig_backend=sig_backend,
        pqc_sig_priv_hex=dsa_priv,
        pqc_sig_kid="mldsa-live",
        kem_backend=kem_backend,
    )
    out = decrypt_with_codex(
        sealed["message"],
        recipient_x25519_priv_hex=x_priv,
        recipient_kem_priv_hex=kem_priv,
        trusted_classical_keys=sender.trusted_keys,
        trusted_pqc_sig_keys={"mldsa-live": dsa_pub},
        pqc_sig_backend=sig_backend,
        kem_backend=kem_backend,
        expected_audience="arca_vault",
    )
    assert out["status"] == "VALID"
    assert "ML-KEM-768" in out["plaintext"]

def test_e2e_sovereign_vault_delegation_pqc_codex_and_aer1(tmp_path):
    import json, pytest
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.delegation_chain import emit_root_delegation, extend_delegation_hop
    from hekt_nova.pqc_hybrid import generate_mldsa65_keypair_hex, create_native_mldsa65_backend
    from hekt_nova.pqc_cipher import (
        HybridKemBackend,
        generate_x25519_keypair_hex,
        generate_mlkem768_keypair_hex,
    )
    from hekt_nova.e2e_vault_pipeline import (
        seal_delegated_codex_envelope,
        process_delegated_codex_envelope,
    )

    # 1. Cadena multi-salto: Orquestador -> Auditor (con recorte de scope)
    orch = SignedAgentEmitter("arca_orchestrator", key_id="orch-k1", audience="arca_auditor")
    auditor = SignedAgentEmitter("arca_auditor", key_id="aud-k1", audience="arca_vault")
    c0 = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE", "ATTEST_ARTIFACT"], body="Init sovereign workflow")
    c1 = extend_delegation_hop(c0, auditor, "AUD", "VERIFY_TRACE", delegated_scope=["VERIFY_TRACE"], body="Audit verified")

    # 2. Claves reales post-cuánticas NIST FIPS 203 (ML-KEM-768) + FIPS 204 (ML-DSA-65) + X25519
    dsa_priv, dsa_pub = generate_mldsa65_keypair_hex()
    kem_priv, kem_pub = generate_mlkem768_keypair_hex()
    x_priv, x_pub = generate_x25519_keypair_hex()
    sig_backend = create_native_mldsa65_backend(dsa_priv)
    kem_backend = HybridKemBackend(algorithm="ML-KEM-768")

    # 3. Empaquetar sobre cifrado anclado al Códice del Arca
    envelope = seal_delegated_codex_envelope(
        delegation_chain=c1,
        secret_payload="Orden soberana cifrada E2E con delegación multi-salto y Códice.",
        codex_entry_file="marnie_1964_sanacion_achamoth.md",
        recipient_x25519_pub_hex=x_pub,
        recipient_kem_pub_hex=kem_pub,
        classical_emitter=auditor,
        pqc_sig_backend=sig_backend,
        pqc_sig_priv_hex=dsa_priv,
        pqc_sig_kid="mldsa-e2e",
        kem_backend=kem_backend,
    )

    # 4. Procesar en el nodo receptor con ledger append-only y recibos AER-1 ('not checked' -> 'verified')
    ledger_file = tmp_path / "e2e_witness.jsonl"
    trust = {**orch.trusted_keys, **auditor.trusted_keys}
    res = process_delegated_codex_envelope(
        envelope=envelope,
        claim_id="e2e-claim-001",
        ledger_path=str(ledger_file),
        trusted_classical_keys=trust,
        trusted_pqc_sig_keys={"mldsa-e2e": dsa_pub},
        pqc_sig_backend=sig_backend,
        kem_backend=kem_backend,
        recipient_x25519_priv_hex=x_priv,
        recipient_kem_priv_hex=kem_priv,
        expected_chain_audiences=["arca_auditor", "arca_vault"],
        expected_vault_audience="arca_vault",
    )

    assert res["status"] == "VALID"
    assert res["delegation_hops"] == 2
    assert res["effective_scope"] == ["VERIFY_TRACE"]
    assert res["plaintext"] == "Orden soberana cifrada E2E con delegación multi-salto y Códice."
    assert [r["verification_status"] for r in res["aer1_lifecycle"]] == ["not checked", "verified"]

    rows = [json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert rows[0]["verdict"] == "NOT_CHECKED"
    assert rows[1]["verdict"] == "MATCH"
    assert rows[1]["prev_hash"] == rows[0]["row_hash"]

def test_sidecar_proxy_delegation_chain_and_aer1_endpoint(tmp_path):
    import json, pytest, threading, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from hekt_nova.a2a_bridge import wrap_hekt_a2a_part
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.delegation_chain import emit_root_delegation, extend_delegation_hop
    from hekt_nova.sidecar_proxy import create_sidecar_server

    class UpstreamOK(BaseHTTPRequestHandler):
        def log_message(self, *a): return
        def do_POST(self):
            raw = b'{"jsonrpc":"2.0","id":1,"result":{"status":"completed"}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    up_srv = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamOK)
    up_port = up_srv.server_address[1]
    threading.Thread(target=up_srv.serve_forever, daemon=True).start()

    orch = SignedAgentEmitter("orch_proxy", key_id="orch-k1", audience="aud_proxy")
    aud = SignedAgentEmitter("aud_proxy", key_id="aud-k1", audience="sidecar-prod")
    trust = {**orch.trusted_keys, **aud.trusted_keys}
    ledger = tmp_path / "proxy_witness.jsonl"

    px_srv = create_sidecar_server(
        "127.0.0.1", 0, f"http://127.0.0.1:{up_port}",
        trust, expected_audience="sidecar-prod", ledger_path=str(ledger),
    )
    px_port = px_srv.server_address[1]
    threading.Thread(target=px_srv.serve_forever, daemon=True).start()

    try:
        c0 = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE", "ATTEST_ARTIFACT"], body="Step 0")
        c1 = extend_delegation_hop(c0, aud, "AUD", "VERIFY_TRACE", delegated_scope=["VERIFY_TRACE"], body="Step 1")
        rpc_ok = {"jsonrpc": "2.0", "id": 1, "method": "tasks/send", "params": {"message": wrap_hekt_a2a_part(c1[1])}}

        req = urllib.request.Request(
            f"http://127.0.0.1:{px_port}/a2a",
            data=json.dumps(rpc_ok).encode("utf-8"),
            headers={"X-HEKT-Chain": json.dumps(c1), "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200

        aer1_res = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{px_port}/audit/aer1", timeout=10).read().decode())
        assert aer1_res["spec"] == "AER-1" and aer1_res["count"] == 2
        assert [r["verification_status"] for r in aer1_res["receipts"]] == ["not checked", "verified"]

        c0_narrow = emit_root_delegation(orch, "AUD", "VERIFY_TRACE", ["VERIFY_TRACE"], body="Narrow")
        fake_hop1 = aud.emit_verified(
            "AUD", "ATTEST_ARTIFACT",
            {"depth": "1", "parent_sha256": __import__("hashlib").sha256(c0_narrow[0].encode()).hexdigest(), "scope": "VERIFY_TRACE,ATTEST_ARTIFACT"},
            body="Escalated",
        )["message"]
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{px_port}/a2a",
            data=json.dumps(rpc_ok).encode("utf-8"),
            headers={"X-HEKT-Chain": json.dumps([c0_narrow[0], fake_hop1]), "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_req, timeout=10)
        assert exc.value.code == 403
        assert json.loads(exc.value.read().decode())["error"]["data"]["reason"] == "SCOPE_ESCALATION_REJECTED"
    finally:
        px_srv.shutdown()
        up_srv.shutdown()

def test_v305_retrospective_immutability_and_a2a_retries(tmp_path):
    import json
    from hekt_nova.aer1_adapter import ledger_row_to_aer1_receipt
    from hekt_nova.e2e_vault_pipeline import _append_resolution_row
    from reconciler_audit import record_unchecked_claim

    ledger = tmp_path / "v305_immutability.jsonl"
    cid = "claim-a2a-occ-01"

    # 1. Ingreso inicial -> NOT_CHECKED ('not checked')
    r0 = record_unchecked_claim("[H::AUD] task=occ1 -> emit=VERIFY_TRACE", claim_id=cid, ledger_path=str(ledger))
    assert ledger_row_to_aer1_receipt(r0)["verification_status"] == "not checked"

    # 2. Primera verificación externa -> MATCH ('verified')
    r1 = _append_resolution_row(str(ledger), cid, "MATCH", "a" * 64, "b" * 64)
    assert ledger_row_to_aer1_receipt(r1)["verification_status"] == "verified"

    # 3. Intento posterior contradictorio sobre el mismo claim_id -> CONFLICT ('verification failed'), sin alterar r1
    r2 = _append_resolution_row(str(ledger), cid, "MISMATCH", "a" * 64, "c" * 64)
    rec2 = ledger_row_to_aer1_receipt(r2)
    assert r2["verdict"] == "CONFLICT"
    assert rec2["verification_status"] == "verification failed"
    assert rec2["reason"] == "DUPLICATE_OR_CONFLICTING_RESOLUTION"

    # Verificar que la resolución original en el ledger sigue intacta ('verified')
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert ledger_row_to_aer1_receipt(rows[1])["verification_status"] == "verified"
    assert ledger_row_to_aer1_receipt(rows[2])["verification_status"] == "verification failed"
    assert rows[2]["prev_hash"] == rows[1]["row_hash"]

    # 4. Reintento A2A como nueva ocurrencia vinculada (retry_of_claim_id)
    r_retry = record_unchecked_claim("[H::AUD] task=occ1_retry -> emit=VERIFY_TRACE", claim_id="claim-a2a-occ-02", ledger_path=str(ledger))
    r_retry["retry_of_claim_id"] = cid
    retry_receipt = ledger_row_to_aer1_receipt(r_retry)
    assert retry_receipt["verification_status"] == "not checked"
    assert retry_receipt["retry_of_claim_id"] == cid

def test_key_history_non_retroactive_revocation_and_anchor(tmp_path):
    import json
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.key_history import KeyHistoryStore, verify_message_with_key_history

    hist_file = tmp_path / "key_history.jsonl"
    kh = KeyHistoryStore(str(hist_file))

    emitter = SignedAgentEmitter("arca_signer", key_id="k-hist-1", audience="audit-vault")

    # 1. Emitir mensaje legítimo antes de la revocación
    msg_past = emitter.emit_verified("AUD", "VERIFY_TRACE", {"task": "historical_op"}, body="Work at t0")["message"]
    signing_ts = int([p.split("=", 1)[1] for p in msg_past.splitlines()[0].split(" | ") if p.startswith("ts=")][0])

    # 2. Registrar clave válida desde signing_ts - 100 y revocarla en signing_ts + 50 con compromiso sin anclaje externo
    kh.register_key("k-hist-1", emitter.public_key_hex, valid_from_ts=signing_ts - 100, agent_id="arca_signer")
    kh.revoke_key(
        "k-hist-1",
        revoked_at_ts=signing_ts + 50,
        reason="KEY_COMPROMISE_REPORTED",
        claimed_compromise_ts=signing_ts - 20,
        external_anchor_sha256=None,
    )

    # 3. Verificar mensaje pasado: sigue VALID (revocación no retroactiva), ordenamiento de compromiso -> "not checked"
    res_past = verify_message_with_key_history(msg_past, kh, expected_audience="audit-vault", seen_nonces=set())
    assert res_past["status"] == "VALID"
    assert res_past["key_history_view"]["key_status_at_ts"] == "ACTIVE_PRIOR_TO_REVOCATION"
    assert res_past["key_history_view"]["compromise_ordering"] == "not checked"

    # 4. Mensaje emitido en o después de la revocación -> REJECTED fail-closed
    kh2 = KeyHistoryStore()
    kh2.register_key("k-hist-1", emitter.public_key_hex, valid_from_ts=signing_ts - 100)
    kh2.revoke_key("k-hist-1", revoked_at_ts=signing_ts)
    res_after = verify_message_with_key_history(msg_past, kh2, expected_audience="audit-vault", seen_nonces=set())
    assert res_after["status"] == "REJECTED"
    assert res_after["reason"] == "KEY_REVOKED_AT_SIGNING_TIME"

    # 5. Verificar cadena hash append-only en key_history.jsonl
    rows = [json.loads(line) for line in hist_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert rows[1]["prev_hash"] == rows[0]["row_hash"]

def test_sidecar_proxy_shadow_audit_mode(tmp_path):
    import json, threading, urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from hekt_nova.sidecar_proxy import create_sidecar_server

    class LegacyEcho(BaseHTTPRequestHandler):
        def log_message(self, *a): return
        def do_POST(self):
            out = b'{"jsonrpc":"2.0","id":1,"result":{"status":"legacy_ok"}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    up = ThreadingHTTPServer(("127.0.0.1", 0), LegacyEcho)
    threading.Thread(target=up.serve_forever, daemon=True).start()

    ledger = tmp_path / "shadow_aer1.jsonl"
    px = create_sidecar_server(
        "127.0.0.1", 0, f"http://127.0.0.1:{up.server_address[1]}",
        trusted_keys={}, expected_audience="prod", ledger_path=str(ledger), shadow_mode=True,
    )
    threading.Thread(target=px.serve_forever, daemon=True).start()

    try:
        unsigned = {"jsonrpc": "2.0", "id": 1, "method": "tasks/send", "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "Legacy call"}]}}}
        req = urllib.request.Request(f"http://127.0.0.1:{px.server_address[1]}/a2a", data=json.dumps(unsigned).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
            assert json.loads(r.read().decode())["result"]["status"] == "legacy_ok"

        audit = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{px.server_address[1]}/audit/aer1", timeout=5).read().decode())
        assert audit["count"] == 2
        assert audit["receipts"][1]["verification_status"] == "verification failed"
    finally:
        px.shutdown()
        up.shutdown()

def test_a2a_agent_card_sha256_and_skill_binding():
    from hekt_nova.agent_runtime import SignedAgentEmitter
    from hekt_nova.a2a_bridge import build_a2a_agent_card, emit_card_bound_a2a_message, verify_a2a_message

    card = build_a2a_agent_card(
        name="ARCA Auditor",
        description="Hermeneutic & cryptographic verifier",
        url="https://example.org",
        skills=[{"id": "verify_codex_entry", "name": "Verify Codex Entry"}],
    )
    emitter = SignedAgentEmitter("arca_auditor", key_id="k-card-1", audience="a2a-peer")

    # 1. Emisión vinculada a card_sha256 + skill declarada -> VALID
    msg_ok = emit_card_bound_a2a_message(
        emitter, card, "AUD", "VERIFY_TRACE", {"run": "r1"}, body="Checked", skill_id="verify_codex_entry"
    )
    res_ok = verify_a2a_message(msg_ok, trusted_keys=emitter.trusted_keys, expected_audience="a2a-peer", seen_nonces=set(), expected_agent_card=card)
    assert res_ok.status == "VALID"

    # 2. Si la AgentCard esperada difiere (capacidad alterada) -> AGENT_CARD_HASH_MISMATCH
    altered_card = dict(card, version="9.9.9")
    res_mismatch = verify_a2a_message(msg_ok, trusted_keys=emitter.trusted_keys, expected_audience="a2a-peer", seen_nonces=set(), expected_agent_card=altered_card)
    assert res_mismatch.status == "REJECTED"
    assert res_mismatch.reason == "AGENT_CARD_HASH_MISMATCH"

    # 3. Si el agente intenta invocar una skill no declarada en la tarjeta -> UNDECLARED_CARD_SKILL
    msg_rogue_skill = emit_card_bound_a2a_message(
        emitter, card, "AUD", "VERIFY_TRACE", {"run": "r2"}, body="Rogue tool", skill_id="unauthorized_transfer"
    )
    res_rogue = verify_a2a_message(msg_rogue_skill, trusted_keys=emitter.trusted_keys, expected_audience="a2a-peer", seen_nonces=set(), expected_agent_card=card)
    assert res_rogue.status == "REJECTED"
    assert res_rogue.reason == "UNDECLARED_CARD_SKILL"
