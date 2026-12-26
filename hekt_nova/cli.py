import json, sys
from hekt_nova.hekt_external_verifier import verify_message
from hekt_nova.reconciler_audit import LEDGER_FILE, verify_ledger_against_checkpoint, verify_ledger_chain

def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--verify-ledger":
        target = sys.argv[2] if len(sys.argv) > 2 else LEDGER_FILE
        ok, info = verify_ledger_chain(target)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        sys.exit(0 if ok else 2)
    if len(sys.argv) >= 5 and sys.argv[1] == "--verify-checkpoint":
        cp = json.loads(open(sys.argv[3], encoding="utf-8").read())
        ok, info = verify_ledger_against_checkpoint(sys.argv[2], checkpoint=cp, trusted_keys={str(cp.get("kid", "")): sys.argv[4]})
        print(json.dumps(info, ensure_ascii=False, indent=2))
        sys.exit(0 if ok else 2)
    if len(sys.argv) < 2:
        print("Uso: hekt-verify '<cabecera HEKT-NOVA>' [ruta_artefacto] | hekt-verify --verify-ledger [ruta_ledger] | hekt-verify --verify-checkpoint <ledger> <checkpoint.json> <pubkey_hex>")
        sys.exit(1)
    raw = open(sys.argv[2], "rb").read() if len(sys.argv) > 2 else None
    res = verify_message(sys.argv[1], canonical_bytes=raw)
    print(json.dumps(res.__dict__, ensure_ascii=False, indent=2))
    sys.exit(0 if res.status == "VALID" else 2)

if __name__ == "__main__":
    main()
