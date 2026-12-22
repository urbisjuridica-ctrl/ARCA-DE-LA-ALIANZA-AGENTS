# CrewAI + HEKT-NOVA Drop-In Separation-of-Duties & AER-1 Guard

Attach `HektCrewAIGuard` to any **CrewAI** `Crew` (`task_callback=guard.task_callback`) and pre-task dispatch boundary to enforce:

1. **Audit independence & separation of duties (`INDEPENDENT_REVIEW_CONFLICT`)**: blocks fail-closed if an agent carrying `independent_review` attempts to execute operational tasks (`incident_routing`).
2. **Pre-dispatch revocation & human-approval gate (`verify_dispatch_boundary`, `-32056`)**: blocks unapproved or revoked tasks before execution.
3. **Verifiable AER-1 (draft-26, Table 1) witness receipt**: signs `[H::AUD] agent=... | task_sha256=... -> emit=COMPLETE_TASK` and appends a cold-verifiable AER-1 receipt to `crewai_aer1.jsonl`.

## Usage with `crewai.Crew`

```python
from crewai import Crew
from hekt_nova.crypto_signer import generate_keypair
from examples.crewai_guard.hekt_crewai_guard import HektCrewAIGuard

priv, pub = generate_keypair()
guard = HektCrewAIGuard(private_key_hex=priv, public_key_hex=pub)

crew = Crew(
    agents=[ops_agent, audit_agent],
    tasks=[route_task],
    task_callback=guard.task_callback,
)
```

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/crewai_guard/hekt_crewai_guard.py
```
