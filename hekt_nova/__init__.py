from hekt_nova.hekt_external_verifier import (
    verify_message,
    verify_external_execution,
    parse_hekt_header,
    canonicalize_json_bytes,
    canonicalize_text_bytes,
    sha256_canonical_json,
    sha256_canonical_text_file,
)
from .crypto_signer import generate_keypair, sign_header_payload, verify_header_signature, HAS_ED25519

__version__ = "3.4.2"

from hekt_nova.integrations import hekt_verified_node, hekt_require_verified_input, verify_node_handoff, HektVerificationError

from hekt_nova.jws_adapter import ed25519_pubkey_to_jwk, hekt_to_detached_jws, verify_detached_jws_hekt

from hekt_nova.pqc_hybrid import HybridPqcBackend, emit_hybrid_pqc_message, verify_hybrid_pqc_message

from hekt_nova.delegation_chain import DelegationChainError, emit_root_delegation, extend_delegation_hop, verify_delegation_chain

from hekt_nova.pqc_cipher import CodexCipherError, HybridKemBackend, generate_x25519_keypair_hex, encrypt_with_codex, decrypt_with_codex

from hekt_nova.pqc_hybrid import is_liboqs_available, generate_mldsa65_keypair_hex, create_native_mldsa65_backend
from hekt_nova.pqc_cipher import generate_mlkem768_keypair_hex

from hekt_nova.e2e_vault_pipeline import seal_delegated_codex_envelope, process_delegated_codex_envelope

from hekt_nova.key_history import KeyHistoryStore, verify_message_with_key_history

from hekt_nova.a2a_bridge import compute_agent_card_sha256, emit_card_bound_a2a_message
from hekt_nova.governance import POLICY_REVISION, compute_policy_digest, evaluate_governance, evaluate_governance_with_receipt
from hekt_nova.governance import DISPATCH_REVOKED_ERROR_CODE, verify_dispatch_boundary
from hekt_nova.a2a_bridge import verify_a2a_handoff
from hekt_nova.aer1_adapter import AER1_SECTION6_OUTCOMES, verify_aer1_draft26_receipt
from hekt_nova.trust_store import DynamicTrustBundle
from hekt_nova.governance import compute_action_params_sha256, issue_human_approval_token, verify_human_approval_token

from hekt_nova.reconciler_audit import verify_ledger_chain, create_ledger_checkpoint, verify_ledger_against_checkpoint
from hekt_nova.governance import verify_dual_human_approval_tokens
from hekt_nova.reconciler_audit import query_ledger_by_correlation
