import pytest
import hekt_nova.reconciler_audit as ra
import hekt_nova.hekt_external_verifier as ev

@pytest.fixture(autouse=True)
def _isolate_witness_ledger(tmp_path, monkeypatch):
    iso = str(tmp_path / "isolated_witness_ledger.jsonl")
    monkeypatch.setattr(ra, "LEDGER_FILE", iso)
    monkeypatch.setattr(ev, "LEDGER_FILE", iso)
