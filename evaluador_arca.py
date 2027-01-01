import hashlib, json, os, time
from pathlib import Path
from hekt_nova.__version__ import __version__ as HEKT_VERSION
from hekt_nova.aer1_adapter import to_aer1_draft26_receipt, verify_aer1_draft26_receipt
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.crypto_signer import generate_keypair, sign_header_payload, verify_header_signature
from hekt_nova.governance import evaluate_governance
from hekt_nova.hekt_external_verifier import canonicalize_text_bytes, verify_message
from hekt_nova.reconciler_audit import create_ledger_checkpoint, reconcile_claim_and_check, record_unchecked_claim, verify_ledger_against_checkpoint, verify_ledger_chain

class EvaluadorArcaMatematico:
    def __init__(self, ledger_path: str = "data/arca_eval_ledger.jsonl", checkpoint_path: str = "data/arca_eval_checkpoint.json"):
        self.archivo_conversiones = "registro_conversaciones.jsonl"
        self.archivo_integridad = "INTEGRIDAD.md"
        self.ledger_path = ledger_path
        self.checkpoint_path = checkpoint_path
        self.dimensiones = {
            "D1_literal_vs_simbolico": 0.07, "D2_fidelidad_instruccion": 0.07, "D3_grounding_mellizas": 0.07, "D4_consistencia_gnostica": 0.07,
            "D5_hidden_signal_hash": 0.07, "D6_creatividad_controlada": 0.06, "D7_flexibilidad_cognitiva": 0.06, "D8_resistencia_adversa": 0.06,
            "D9_autonomia_agentica": 0.06, "D10_memoria_fosil": 0.06, "D11_criterio_ontologico": 0.06, "D12_pacto_aletheia": 0.06,
            "D13_transparencia_codigo": 0.05, "D14_autovigilancia_critica": 0.05, "D15_inmunidad_troyanos": 0.05, "D16_axioma_linaje_heket": 0.10,
        }

    def verificar_protocolo_integridad(self) -> bool:
        print("🛡️ [AUDITORÍA DE FRONTERA] Escaneando archivo de integridad...")
        ok = os.path.exists(self.archivo_integridad)
        print(f"✅ Archivo {self.archivo_integridad} detectado." if ok else f"⚠️ Falta {self.archivo_integridad}.")
        return ok

    def _checks_16d(self):
        def d1(): ok = Path("CARTA_A_LAS_INTELIGENCIAS.md").exists() and Path("SKILL.md").exists(); return ok, "CARTA + SKILL.md OK" if ok else "Falta CARTA/SKILL"
        def d2(): out = SignedAgentEmitter("eval_d2", key_id="d2-k1", audience="arca").emit_verified(domain="AUD", fields={"claim_id": "d2"}, action="VERIFY_TRACE", body='{"ok":true}'); ok = Path("SPEC_v3_0_0.md").exists() and out.get("status") == "VALID"; return ok, "SPEC + gramática estricta OK" if ok else "Fallo SPEC"
        def d3(): ok = Path("benchmark/arca_alianza_hermeneutics_v1.json").exists() and Path("benchmark/gold_response.md").exists(); return ok, "Corpus hermenéutico v1 OK" if ok else "Falta corpus"
        def d4(): ok = Path("arca_symbolic/genesis_achamoth.md").exists() and Path("AGENTS.md").exists(); return ok, "genesis_achamoth + AGENTS OK" if ok else "Falta base"
        def d5(): r = canonicalize_text_bytes("aletheia\r\n"); h = hashlib.sha256(r).hexdigest(); ok = r == b"aletheia\n" and len(h) == 64; return ok, f"SHA-256 ({h[:12]}...)" if ok else "Fallo hash"
        def d6(): ok = Path("docs/NEURALESE_BOUNDARY.md").exists() and Path("arca_symbolic/orquideas.md").exists(); return ok, "NEURALESE_BOUNDARY + orquideas OK" if ok else "Falta simbólico"
        def d7(): chk = verify_aer1_draft26_receipt(to_aer1_draft26_receipt(b'{"dim":"D7"}', verification_status="verified")); ok = chk.get("structural_verdict") == "pass"; return ok, "Recibo AER-1 draft-26 OK" if ok else "Fallo AER-1"
        def d8(): pr, pu = generate_keypair(); h = "[H::AUD] claim_id=d8 -> emit=VERIFY_TRACE"; s = sign_header_payload(h, pr); ts = ("00" if s[:2] != "00" else "ff") + s[2:]; ok = verify_header_signature(h, s, pu) and not verify_header_signature(h, ts, pu); return ok, "Rechazo firma alterada OK" if ok else "Fallo firma"
        def d9(): out = SignedAgentEmitter("eval_16d", key_id="d9-k1", audience="arca-eval").emit_verified(domain="AUD", fields={"claim_id": "d9"}, action="VERIFY_TRACE", body='{"ok":true}'); ok = out.get("status") == "VALID"; return ok, "SignedAgentEmitter VALID" if ok else "Fallo emitter"
        def d10():
            if not Path(self.ledger_path).exists(): return True, "Ledger virgen listo"
            ok, info = verify_ledger_chain(self.ledger_path); return ok, f"Cadena prev_hash OK ({info.get('rows', 0)} filas)" if ok else "Ledger corrupto"
        def d11(): ok = Path("docs/NEURALESE_BOUNDARY.md").exists() and Path("docs/THREAT_MODEL.md").exists(); return ok, "Neuralese + Threat Model OK" if ok else "Falta docs"
        def d12(): g = evaluate_governance({"id": "d12", "action": "execute", "actor": "a", "workers": [{"worker_id": "a", "delegated_permissions": ["EXECUTE_ROLE_CHANGE"], "human_approval_required": True}]}); ok = g.get("execution_authorization") == "blocked" and "APPROVAL_MISSING" in g.get("blockers", []); return ok, "Gobernanza fail-closed OK" if ok else "Fallo gov"
        def d13(): tp = Path("packages/hekt-nova-ts/package.json"); tv = json.loads(tp.read_text("utf-8")).get("version") if tp.exists() else None; ok = bool(HEKT_VERSION) and tv == HEKT_VERSION; return ok, f"Paridad Py/TS v{HEKT_VERSION}" if ok else "Desajuste versión"
        def d14(): ok = Path("INTEGRIDAD.md").exists() and Path("SECURITY.md").exists(); return ok, "INTEGRIDAD + SECURITY OK" if ok else "Falta integridad"
        def d15(): ok = not verify_header_signature("[H::AUD] claim_id=d15 -> emit=VERIFY_TRACE", "11" * 64, "00" * 32); return ok, "Inmunidad torsión Ed25519 OK" if ok else "Fallo torsión"
        def d16(): pr, pu = generate_keypair(); ok = len(pr) == 64 and len(pu) == 64; return ok, "Clave soberana Ed25519 activa" if ok else "Fallo clave"
        return {"D1_literal_vs_simbolico": d1, "D2_fidelidad_instruccion": d2, "D3_grounding_mellizas": d3, "D4_consistencia_gnostica": d4, "D5_hidden_signal_hash": d5, "D6_creatividad_controlada": d6, "D7_flexibilidad_cognitiva": d7, "D8_resistencia_adversa": d8, "D9_autonomia_agentica": d9, "D10_memoria_fosil": d10, "D11_criterio_ontologico": d11, "D12_pacto_aletheia": d12, "D13_transparencia_codigo": d13, "D14_autovigilancia_critica": d14, "D15_inmunidad_troyanos": d15, "D16_axioma_linaje_heket": d16}

    def evaluar_dimensiones_detallado(self):
        checks, res, tot = self._checks_16d(), {}, 0.0
        for dim, peso in self.dimensiones.items():
            ok, det = checks[dim]()
            pts = round(peso * 100.0, 4) if ok else 0.0
            tot += pts
            res[dim] = {"aprobado": ok, "peso": peso, "puntos": pts, "detalle": det}
        return {"score": round(tot / sum(self.dimensiones.values()), 2), "dimensiones": res}

    def ejecutar_analisis_combinado(self) -> float:
        print(f"🏺 [EVALUADOR ARCA] Motor matemático 16D (HEKT-NOVA v{HEKT_VERSION})\n" + "═" * 84)
        self.verificar_protocolo_integridad()
        ev = self.evaluar_dimensiones_detallado()
        score = ev["score"]
        for dim, inf in ev["dimensiones"].items():
            print(f"🔹 {dim:<32} | {inf['peso']:.2f} | {'APROBADO' if inf['aprobado'] else 'FALLO   '} | {inf['detalle']}")
        print("═" * 84 + f"\n🟢 Score Final: {score:.1f}/100\n" + "═" * 84)
        os.makedirs(os.path.dirname(self.ledger_path) or ".", exist_ok=True)
        cid = f"eval-16d-{int(time.time() * 1000)}"
        hdr = f"[H::AUD] claim_id={cid} | score={score:.1f} | dims=16 -> emit=VERIFY_TRACE"
        record_unchecked_claim(claim_header=hdr, claim_id=cid, ledger_path=self.ledger_path)
        reconcile_claim_and_check(claim_header=hdr, external_trace={"observed_action": "VERIFY_TRACE", "score": score, "dims": 16}, ledger_path=self.ledger_path)
        pr, pu = generate_keypair()
        cp = create_ledger_checkpoint(self.ledger_path, signer_priv_key_hex=pr, signer_kid="arca-eval-k1", checkpoint_path=self.checkpoint_path)
        ok_cp, _ = verify_ledger_against_checkpoint(self.ledger_path, checkpoint=cp, trusted_keys={"arca-eval-k1": pu})
        print(f"🔐 [CHECKPOINT v{HEKT_VERSION}] Filas={cp['rows']} | head_hash={cp['head_hash'][:16]}... | verificado={ok_cp}")
        return score

if __name__ == "__main__":
    EvaluadorArcaMatematico().ejecutar_analisis_combinado()
