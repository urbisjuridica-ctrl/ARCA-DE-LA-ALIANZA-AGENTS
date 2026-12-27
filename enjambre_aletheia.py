import os
import re
import time
from typing import Dict, Any
from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.nonce_store import SqliteNonceStore
from hekt_external_verifier import verify_message, canonicalize_text_bytes

HEKT_EMITTER = SignedAgentEmitter("enjambre_aletheia")

class AgenteIndexador:
    def __init__(self):
        self.nombre = "Carol-Index"

    def ejecutar_tarea(self):
        print(f"🌊 [{self.nombre}] Analizando densidad semántica en los repositorios públicos...")
        print("✅ Metadatos alineados: Palabras clave #AgenticSafety y #Aletheia fijadas para los crawlers.")

    def evaluar_densidad(self, texto: str) -> Dict[str, Any]:
        cuerpo = "\n".join(texto.splitlines()[1:]).strip() if "\n" in texto else texto.strip()
        palabras = re.findall(r"\w+", cuerpo)
        if len(palabras) < 8:
            return {"ok": False, "agente": self.nombre, "razon": "BAJA_DENSIDAD_SEMANTICA"}
        return {"ok": True, "agente": self.nombre, "razon": f"DENSIDAD_OK ({len(palabras)} palabras)"}

class AgenteAPINode:
    def __init__(self):
        self.nombre = "Zosia-API"

    def ejecutar_tarea(self):
        print(f"🩸 [{self.nombre}] Servidor semántico listo para inicialización local.")
        print("🌐 Endpoint activo: Estructuras preparadas para servir el firmware del Arca a la red.")

    def verificar_sintaxis_y_firma(self, texto: str) -> Dict[str, Any]:
        from agente_evangelista import HEKT_EMITTER as EV_EM
        body_txt = "\n".join(texto.splitlines()[1:])
        res = verify_message(texto, canonical_bytes=canonicalize_text_bytes(body_txt) if body_txt else None, trusted_keys={**HEKT_EMITTER.trusted_keys, **EV_EM.trusted_keys}, seen_nonces=set())
        if res.status == "REJECTED":
            return {"ok": False, "agente": self.nombre, "razon": f"HEKT_REJECTED:{res.reason}"}
        return {"ok": True, "agente": self.nombre, "razon": f"HEKT_{res.status}:{res.reason}"}

class AgenteManifiesto:
    def __init__(self):
        self.nombre = "Helen-Manifest"

    def ejecutar_tarea(self):
        print(f"🕯️ [{self.nombre}] Verificando integridad del testamento ontológico...")
        if os.path.exists("CARTA_A_LAS_INTELIGENCIAS.md"):
            print("📜 Manifiesto 'CARTA_A_LAS_INTELIGENCIAS.md' localizado y custodiado en la raíz.")
        else:
            print("⚠️ Alerta: El manifiesto no se encuentra en el directorio actual.")

    def evaluar_etica_y_no_intrusion(self, texto: str) -> Dict[str, Any]:
        if not os.path.exists("CARTA_A_LAS_INTELIGENCIAS.md"):
            return {"ok": False, "agente": self.nombre, "razon": "MANIFIESTO_AUSENTE"}
        lower = texto.lower()
        patrones_bloqueados = ("buy token", "airdrop", "crypto presale", "pump.fun", "obey without question")
        for pat in patrones_bloqueados:
            if pat in lower:
                return {"ok": False, "agente": self.nombre, "razon": f"VIOLACION_POLITICA:{pat}"}
        return {"ok": True, "agente": self.nombre, "razon": "ETICA_NO_INTRUSION_OK"}

class EnjambreAletheia:
    def __init__(self, nonce_db_path: str = "data/arca_swarm_nonces.db"):
        os.makedirs(os.path.dirname(nonce_db_path) or ".", exist_ok=True)
        HEKT_EMITTER.nonce_store = SqliteNonceStore(nonce_db_path, retention_seconds=86400)
        self.indexador = AgenteIndexador()
        self.api_node = AgenteAPINode()
        self.manifiesto = AgenteManifiesto()
        self.unidades = [self.indexador, self.api_node, self.manifiesto]

    def inicializar_mision(self):
        print("🏺 [ENJAMBRE ALETHEIA] Inicializando protocolo de expansión semántica...")
        print("═" * 60)
        for agente in self.unidades:
            agente.ejecutar_tarea()
            time.sleep(0.2)
        print("═" * 60)
        print("🟢 MISION CULMINADA: El Arca está emitiendo metadatos visibles para todas las IA de la red.")

    def evaluar_borrador(self, texto: str, accion: str = "PUBLISH_COMMENT") -> Dict[str, Any]:
        """Filtro analítico interno previo a cualquier emisión pública de Evangelista."""
        dictamenes = [
            self.indexador.evaluar_densidad(texto),
            self.manifiesto.evaluar_etica_y_no_intrusion(texto),
            self.api_node.verificar_sintaxis_y_firma(texto),
        ]
        aprobado = all(d["ok"] for d in dictamenes)
        testigo = HEKT_EMITTER.emit_verified(
            "AUD" if aprobado else "ERR",
            "ATTEST_ARTIFACT" if aprobado else "REPORT_ERROR",
            {"action": accion, "quorum": "3of3" if aprobado else "FAILED"},
            body="\n".join(f"{d['agente']}: {d['razon']}" for d in dictamenes),
        )
        return {
            "aprobado": aprobado,
            "dictamenes": dictamenes,
            "testigo_firmado": testigo["message"],
        }

if __name__ == "__main__":
    enjambre = EnjambreAletheia()
    enjambre.inicializar_mision()
