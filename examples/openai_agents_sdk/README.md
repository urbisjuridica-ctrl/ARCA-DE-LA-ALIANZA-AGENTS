# OpenAI Agents SDK + HEKT-NOVA Drop-In Guardrail

Wrap any `@function_tool` from the **OpenAI Agents SDK** (`openai-agents`) with `@hekt_verified_tool` to enforce:

1. **Pre-dispatch revocation & human-approval gate (`verify_dispatch_boundary`, `-32056`)**: blocks execution fail-closed if human approval is missing or a grant/key was revoked while queued.
2. **Cryptographic Ed25519 Claim attestation**: signs `[H::AUD] tool=... | input_sha256=... -> emit=EXECUTE_TOOL` before invoking the tool.
3. **Verifiable AER-1 (draft-26, Table 1) witness receipt**: hashes canonical input + output bytes and appends a cold-verifiable AER-1 receipt to `openai_agent_aer1.jsonl`.

## Usage with `openai-agents`

```python
from agents import Agent, function_tool
from hekt_nova.crypto_signer import generate_keypair
from examples.openai_agents_sdk.hekt_openai_guard import hekt_verified_tool

priv, pub = generate_keypair()

@function_tool
@hekt_verified_tool(
    tool_name="approve_payroll_batch",
    private_key_hex=priv,
    public_key_hex=pub,
    require_human_approval=True,
)
def approve_payroll_batch(batch_id: str) -> str:
    return f"Batch {batch_id} released"
```

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/openai_agents_sdk/hekt_openai_guard.py
```
