use std::collections::{BTreeMap, BTreeSet};

pub const ALLOWED_DOMAINS: &[&str] = &[
    "AGT", "VER", "AUD", "ETH", "ERR", "DOC", "HER", "EPI", "LAW", "OPT", "CMP", "SYM", "END",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedHeader {
    pub domains: Vec<String>,
    pub fields: BTreeMap<String, String>,
    pub action: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VerifyOutcome {
    pub status: &'static str,
    pub reason: &'static str,
}

fn has_forbidden_unicode(s: &str) -> bool {
    s.chars().any(|c| {
        let u = c as u32;
        c.is_control()
            || matches!(
                u,
                0x00A0 | 0x2000..=0x200F | 0x2028..=0x202F | 0x205F..=0x206F | 0x3000 | 0xFEFF
            )
    })
}

fn is_valid_token(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b':' | b',' | b'/' | b'%'))
}

pub fn parse_hekt_header(message: &str) -> Result<ParsedHeader, &'static str> {
    if message.is_empty() {
        return Err("EMPTY_MESSAGE");
    }
    if message.starts_with(char::is_whitespace) {
        return Err("LEADING_WHITESPACE");
    }
    let header_line = message.split('\n').next().unwrap_or("");
    if header_line.ends_with('\r') || header_line.ends_with(' ') || header_line.ends_with('\t') {
        return Err("TRAILING_WHITESPACE");
    }
    if has_forbidden_unicode(header_line) {
        return Err("FORBIDDEN_UNICODE_CONTROL");
    }

    let arrow_parts: Vec<&str> = header_line.split(" -> emit=").collect();
    if arrow_parts.len() != 2 {
        return Err("INVALID_EMIT_TRANSITION");
    }
    let left = arrow_parts[0];
    let action = arrow_parts[1];
    if action.is_empty()
        || !action
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_')
    {
        return Err("INVALID_EMIT_ACTION");
    }

    let tokens: Vec<&str> = left.split(' ').collect();
    let mut domains = Vec::new();
    let mut idx = 0usize;
    while idx < tokens.len() && tokens[idx].starts_with("[H::") && tokens[idx].ends_with(']') {
        let dom = &tokens[idx][4..tokens[idx].len() - 1];
        if dom.len() != 3 || !ALLOWED_DOMAINS.contains(&dom) {
            return Err("UNKNOWN_OR_INVALID_DOMAIN");
        }
        domains.push(dom.to_string());
        idx += 1;
    }
    if domains.is_empty() {
        return Err("MISSING_DOMAIN_PREFIX");
    }

    let kv_str = tokens[idx..].join(" ");
    if kv_str.is_empty() {
        return Err("MISSING_KEY_VALUE_FIELDS");
    }

    let mut fields = BTreeMap::new();
    let mut seen_keys = BTreeSet::new();
    for seg in kv_str.split(" | ") {
        let eq = seg.find('=').ok_or("MALFORMED_KV_PAIR")?;
        let k = &seg[..eq];
        let v = &seg[eq + 1..];
        if k.is_empty()
            || !k
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
        {
            return Err("INVALID_FIELD_KEY");
        }
        if !seen_keys.insert(k.to_string()) {
            return Err("DUPLICATE_FIELD_KEY");
        }
        if !is_valid_token(v) {
            return Err("INVALID_FIELD_VALUE");
        }
        fields.insert(k.to_string(), v.to_string());
    }

    Ok(ParsedHeader {
        domains,
        fields,
        action: action.to_string(),
    })
}

pub fn verify_header_structure(message: &str) -> VerifyOutcome {
    match parse_hekt_header(message) {
        Err(reason) => VerifyOutcome {
            status: "REJECTED",
            reason,
        },
        Ok(parsed) => {
            let high_trust = parsed
                .domains
                .iter()
                .any(|d| matches!(d.as_str(), "AUD" | "ETH" | "ERR"));
            if high_trust && (!parsed.fields.contains_key("kid") || !parsed.fields.contains_key("sig")) {
                return VerifyOutcome {
                    status: "REJECTED",
                    reason: "FAIL_CLOSED_MISSING_SIGNATURE",
                };
            }
            if parsed.fields.contains_key("sig") {
                VerifyOutcome {
                    status: "WELL_FORMED",
                    reason: "SIGNATURE_PRESENT_AWAITING_CRYPTO",
                }
            } else {
                VerifyOutcome {
                    status: "WELL_FORMED",
                    reason: "OK_UNSIGNED_LOW_TRUST",
                }
            }
        }
    }
}

/// Punto de entrada C-ABI / WebAssembly sin dependencias externas:
/// Devuelve 0 = WELL_FORMED, 1 = REJECTED (fail-closed)
#[no_mangle]
pub extern "C" fn hekt_verify_utf8_ptr(ptr: *const u8, len: usize) -> u32 {
    if ptr.is_null() {
        return 1;
    }
    let slice = unsafe { std::slice::from_raw_parts(ptr, len) };
    let Ok(text) = std::str::from_utf8(slice) else {
        return 1;
    };
    match verify_header_structure(text).status {
        "WELL_FORMED" | "VALID" => 0,
        _ => 1,
    }
}

const ED25519_L: [u8; 32] = [
    0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58,
    0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10,
];

fn is_canonical_s(s_bytes: &[u8; 32]) -> bool {
    for i in (0..32).rev() {
        if s_bytes[i] < ED25519_L[i] {
            return true;
        }
        if s_bytes[i] > ED25519_L[i] {
            return false;
        }
    }
    false
}

#[wasm_bindgen]
pub fn verify_header_signature_wasm(payload: &str, sig_hex: &str, pub_hex: &str) -> bool {
    use ed25519_dalek::{Signature, Verifier, VerifyingKey};
    let Ok(sig_vec) = hex::decode(sig_hex.trim()) else { return false; };
    let Ok(pub_vec) = hex::decode(pub_hex.trim()) else { return false; };
    let Ok(sig_arr): Result<[u8; 64], _> = sig_vec.try_into() else { return false; };
    let Ok(pub_arr): Result<[u8; 32], _> = pub_vec.try_into() else { return false; };
    let mut s_part = [0u8; 32];
    s_part.copy_from_slice(&sig_arr[32..64]);
    if !is_canonical_s(&s_part) {
        return false;
    }
    let Ok(vk) = VerifyingKey::from_bytes(&pub_arr) else { return false; };
    let sig = Signature::from_bytes(&sig_arr);
    vk.verify(payload.as_bytes(), &sig).is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_rejects_malleated_high_s_scalar() {
        let mut high_s = [0xffu8; 32];
        assert!(!is_canonical_s(&high_s));
        high_s[31] = 0x00;
        assert!(is_canonical_s(&high_s));
    }

    #[test]
    fn test_rejects_invalid_hex_or_torsion_key() {
        assert!(!verify_header_signature_wasm("[H::AUD] a=1 -> emit=OK", "zz", "00"));
        let zero_pub = "00".repeat(32);
        let dummy_sig = "11".repeat(64);
        assert!(!verify_header_signature_wasm("[H::AUD] a=1 -> emit=OK", &dummy_sig, &zero_pub));
    }
}
