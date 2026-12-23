import pytest
import hekt_nova.reconciler_audit as ra
import hekt_nova.hekt_external_verifier as ev
import reconciler_audit as ra_root
import hekt_external_verifier as ev_root

@pytest.fixture(autouse=True)
def _isolate_witness_ledger(tmp_path, monkeypatch):
    iso = str(tmp_path / "isolated_witness_ledger.jsonl")
    for mod in (ra, ev, ra_root, ev_root):
        monkeypatch.setattr(mod, "LEDGER_FILE", iso)
    for mod in (ra, ra_root):
        for fn_name in dir(mod):
            fn = getattr(mod, fn_name)
            if callable(fn) and getattr(fn, "__defaults__", None) and "witness_ledger.jsonl" in fn.__defaults__:
                defs = tuple(iso if d == "witness_ledger.jsonl" else d for d in fn.__defaults__)
                monkeypatch.setattr(fn, "__defaults__", defs)
