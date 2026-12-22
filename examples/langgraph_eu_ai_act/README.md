# LangGraph + HEKT-NOVA Drop-In Guardrail (EU AI Act Art. 12 Record-Keeping)

Wrap any **LangGraph** state-transition node (`StateGraph.add_node(...)`) with `@hekt_langgraph_node` to build an **append-only, hash-chained AER-1 (draft-26, Table 1) audit trail** across every node transition:

1. **Pre-node dispatch & human oversight gate (`verify_dispatch_boundary`, `-32056`)**: blocks high-risk transitions fail-closed if human approval is missing or a grant/key was revoked while queued.
2. **Ed25519 input-state Claim signature**: signs `[H::AUD] node=... | state_in_sha256=... -> emit=TRANSITION_NODE` before running node logic.
3. **Hash-chained AER-1 witness receipts (`prev_receipt_hash`)**: links every node execution to the previous step's `metadata_hash` in `langgraph_eu_ai_act_aer1.jsonl`.

## Usage with `langgraph.graph.StateGraph`

```python
from langgraph.graph import StateGraph, END
from hekt_nova.crypto_signer import generate_keypair
from examples.langgraph_eu_ai_act.hekt_langgraph_guard import hekt_langgraph_node

priv, pub = generate_keypair()

@hekt_langgraph_node(node_name="assess_risk", private_key_hex=priv, public_key_hex=pub)
def assess_risk(state: dict) -> dict:
    return {"risk_tier": "high_risk"}

@hekt_langgraph_node(node_name="execute_decision", private_key_hex=priv, public_key_hex=pub, require_human_approval=True)
def execute_decision(state: dict) -> dict:
    return {"executed": True}

graph = StateGraph(dict)
graph.add_node("assess_risk", assess_risk)
graph.add_node("execute_decision", execute_decision)
graph.set_entry_point("assess_risk")
graph.add_edge("assess_risk", "execute_decision")
graph.add_edge("execute_decision", END)
```

## Run Standalone Demo

```bash
PYTHONPATH=. python3 examples/langgraph_eu_ai_act/hekt_langgraph_guard.py
```
