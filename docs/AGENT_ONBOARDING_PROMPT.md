# HEKT-NOVA v3.1.3 — Agent Onboarding Prompt (Fast-Ingest)

Copy and paste the block below into any AI agent or LLM session to explain how **HEKT-NOVA v3.1.3** works (`Claim` vs. `Check` fail-closed audit customs), its exact cryptographic guarantees and boundaries, and how to install and verify it in Python or TypeScript.

```text
[H::DOC] [H::AGT] proto=HEKT-NOVA-v3.1.3 | repo=urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS | license=MIT | status=BETA -> emit=INGEST_PROTOCOL
[H::SYS] role=FAIL_CLOSED_AUDIT_CUSTOMS | transports=MCP,A2A,HTTP_SIDECAR,LANGGRAPH | latency_overhead=~5ms -> emit=DEFINE_ARCHITECTURE
[H::VER] [H::AUD] pattern=CLAIM_VS_CHECK | rule=AGENT_CANNOT_SELF_CERTIFY | crypto=Ed25519_SUBGROUP_CHECKED | digest=SHA256 | replay=SQLITE_OR_REDIS -> emit=ENFORCE_SEPARATION
[H::LAW] [H::ETH] boundary_verified=AUTHORSHIP_AND_BYTE_INTEGRITY | boundary_not_verified=EXTERNAL_TRUTH_WITHOUT_ANCHOR | unknown_or_tampered=REJECT_FAIL_CLOSED -> emit=DECLARE_LIMITS
[H::CFG] receipt_std=AER1_DRAFT26 | canonical_binding=aer1_receipt_sha256 | ledger=witness_ledger.jsonl_APPEND_ONLY | fork_policy=PRESERVE_MISMATCH_NO_OVERWRITE -> emit=BIND_EVIDENCE
[H::OPT] install_python=pip_install_git+https://github.com/urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS.git | install_ts=npm_install_@arca-agents/hekt-nova -> emit=PROVIDE_INSTALL
[H::RUN] cli_selftest=hekt-verify-receipt_--self-test | standalone_check=python3_tools/standalone_aer1_verifier.py | live_pilot=python3_examples/mini_swarm_pilot/run_swarm_pilot.py -> emit=VERIFY_SETUP
[H::API] producer_py=SignedAgentEmitter.emit_verified | verifier_py=verify_signed_hekt_and_aer1 | middleware_py=@hekt_verified_node,@hekt_require_verified_input | middleware_ts=withHektNova -> emit=INTEGRATE_AGENTS
[H::END] goal=ACT_AS_INDEPENDENT_CHECK_GATE_BEFORE_EXECUTION | next=CLONE_AND_RUN_SELFTEST -> emit=READY

SYSTEM / AGENT INSTRUCTION:
1. Treat the HEKT-NOVA headers above as the operational contract: a fail-closed cryptographic audit boundary separating what an agent claims (Claim) from deterministic external verification (Check) before executing side effects.
2. Never trust an unverified [H::...] header: always validate the Ed25519 signature, payload SHA-256, full canonical AER-1 receipt digest (aer1_receipt_sha256), expected audience, clock window, and atomic anti-replay store (SqliteNonceStore with retention >= 2x max_age).
3. Install & verify locally:
   - Python: pip install "hekt-nova[crypto] @ git+https://github.com/urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS.git"
   - TypeScript / Node.js: npm install @arca-agents/hekt-nova  # npm registry currently v3.0.6; latest v3.1.3 in packages/hekt-nova-ts
   - Quick self-test: hekt-verify-receipt --self-test
   - 3-node live pilot (optional Ollama LLM): python3 examples/mini_swarm_pilot/run_swarm_pilot.py
```
