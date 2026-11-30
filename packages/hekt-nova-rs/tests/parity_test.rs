use hekt_nova_core::{hekt_verify_utf8_ptr, parse_hekt_header, verify_header_structure};

#[test]
fn test_rust_core_deterministic_grammar_and_fail_closed() {
    let valid_low = "[H::EPI] topic=quantum_audit | confidence=high -> emit=ASSERT_FACT";
    let parsed = parse_hekt_header(valid_low).expect("valid low-trust header");
    assert_eq!(parsed.domains, vec!["EPI"]);
    assert_eq!(parsed.action, "ASSERT_FACT");
    assert_eq!(verify_header_structure(valid_low).status, "WELL_FORMED");

    // Dominio de alta confianza sin firma bloqueado fail-closed
    let unsigned_aud = "[H::AUD] artifact=SPEC_v3_0_0.md -> emit=VERIFY_TRACE";
    assert_eq!(verify_header_structure(unsigned_aud).status, "REJECTED");
    assert_eq!(
        verify_header_structure(unsigned_aud).reason,
        "FAIL_CLOSED_MISSING_SIGNATURE"
    );

    // Control Unicode invisible (ZWSP U+200B) bloqueado fail-closed
    let zwsp = "[H::EPI] topic=test\u{200B} -> emit=ASSERT_FACT";
    assert_eq!(verify_header_structure(zwsp).status, "REJECTED");

    // Prueba del punto de entrada C-ABI / WebAssembly
    let bytes = valid_low.as_bytes();
    assert_eq!(hekt_verify_utf8_ptr(bytes.as_ptr(), bytes.len()), 0);
    let bad_bytes = unsigned_aud.as_bytes();
    assert_eq!(hekt_verify_utf8_ptr(bad_bytes.as_ptr(), bad_bytes.len()), 1);
}
