# Anthropic Claude Agent SDK + HEKT-NOVA Drop-In Hooks (`PreToolUse` / `PostToolUse`)

Attach `HektClaudeAgentHooks` to **Anthropic's Claude Agent SDK** (`claude-agent-sdk`) via `ClaudeAgentOptions(hooks=...)` to enforce:

1. **Fail-closed `PreToolUse` gate (`permissionDecision="deny"`)**: blocks unauthorized tools, missing human approval on destructive tools (`Bash`, `Write`, `Edit`), or revoked grants (`verify_dispatch_boundary`, `-32056`) before execution.
2. **Ed25519 Claim signature**: signs `[H::AUD] claude_tool=... | input_sha256=... -> emit=EXECUTE_TOOL` prior to running the tool.
3. **Verifiable AER-1 (draft-26, Table 1) witness receipt (`PostToolUse`)**: seals input digest + `tool_response` into `claude_agent_aer1.jsonl`.

## Usage with `claude_agent_sdk`

```python
from claude_agent_sdk import ClaudeAgentOptions, HookMatcher
from hekt_nova.crypto_signer import generate_keypair
from examples.claude_agent_sdk.hekt_claude_hooks import HektClaudeAgentHooks

priv, pub = generate_keypair()
hekt_hooks = HektClaudeAgentHooks(private_key_hex=priv, public_key_hex=pub)

options = ClaudeAgentOptions(
    hooks={
        "PreToolUse": [HookMatcher(hooks=[hekt_hooks.pre_tool_use])],
        "PostToolUse": [HookMatcher(hooks=[hekt_hooks.post_tool_use])],
    }
)
```

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/claude_agent_sdk/hekt_claude_hooks.py
```
