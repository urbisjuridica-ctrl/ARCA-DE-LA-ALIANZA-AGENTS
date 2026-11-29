from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.integrations import hekt_verified_node, hekt_require_verified_input

researcher = SignedAgentEmitter(agent_name="researcher_node", key_id="res-k1", audience="langgraph-prod")
TRUST_STORE = {**researcher.trusted_keys}
NONCES = set()

@hekt_verified_node(emitter=researcher, domain="AUD", action="VERIFY_TRACE")
def researcher_node(state: dict) -> dict:
    return {"claim": "EU AI Act Art. 12 requires tamper-evident logging", "confidence": 0.99}

@hekt_require_verified_input(trusted_keys=TRUST_STORE, expected_audience="langgraph-prod", seen_nonces=NONCES)
def supervisor_node(state: dict) -> dict:
    return {"published": True, "verified_claim": state["claim"]}

if __name__ == "__main__":
    out_state = researcher_node({"query": "Art 12 audit"})
    final_state = supervisor_node(out_state)
    print("✅ Verified multi-agent handoff:", final_state)
