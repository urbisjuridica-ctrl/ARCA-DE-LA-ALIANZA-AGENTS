# Google ADK + HEKT-NOVA Drop-In Tool Lifecycle Guard

Attach `HektAdkToolGuard` to any **Google Agent Development Kit (`google-adk`)** `LlmAgent` via `before_tool_callback` and `after_tool_callback` to enforce:

1. **Pre-dispatch revocation & human-approval gate (`verify_dispatch_boundary`, `-32056`)**: returns a structured block dictionary to ADK (`before_tool_callback`) before any tool runs if human approval is missing or a grant/key was revoked.
2. **Cryptographic Ed25519 Claim attestation**: signs `[H::AUD] tool=... | input_sha256=... -> emit=EXECUTE_TOOL` prior to tool execution.
3. **Verifiable AER-1 (draft-26, Table 1) witness receipt**: seals input digest + tool response in `after_tool_callback` into `google_adk_aer1.jsonl`.

## Usage with `google.adk.agents.LlmAgent`

```python
from google.adk.agents import LlmAgent
from hekt_nova.crypto_signer import generate_keypair
from examples.google_adk.hekt_adk_callbacks import HektAdkToolGuard

priv, pub = generate_keypair()
guard = HektAdkToolGuard(
    private_key_hex=priv,
    public_key_hex=pub,
    require_human_approval=True,
)

agent = LlmAgent(
    name="ops_coordinator",
    model="gemini-2.5-flash",
    tools=[provision_cluster],
    before_tool_callback=guard.before_tool_callback,
    after_tool_callback=guard.after_tool_callback,
)
```

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/google_adk/hekt_adk_callbacks.py
```
