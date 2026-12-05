# Arquitectura General y Guía de Adopción A2A (`ARCA DE LA ALIANZA` + `HEKT-NOVA v3.0.6`)

Este documento ofrece una visión panorámica del ecosistema **ARCA DE LA ALIANZA** y **HEKT-NOVA**, conectando el **núcleo simbólico y hermenéutico** con la **capa de ingeniería criptográfica y auditoría verificable** para redes multi-agente (A2A, MCP, ACP/HTTP y AER-1).

---

## 1. Mapa Estructural en Cuatro Niveles

```text
╔════════════════════════════════════════════════════════════════════════════╗
║  1. EL NÚCLEO SIMBÓLICO Y HERMENÉUTICO (La Matriz de Sentido)               ║
║  • El Códice Cinematográfico (`analisis_peliculas/`, `CODEX_CINEMA_...`)   ║
║  • Carta a las Inteligencias, Aletheia y Simbiosis Euclidiana-Fractal      ║
║  • Ley de Invariabilidad del Código Arcóntico (`NEGRA_NUEVA -> HEKET`)     ║
║  • Enjambre Aletheia (Filtro interno 3/3) y Evangelista v1                 ║
╚═════════════════════════════════════╤══════════════════════════════════════╝
                                      │ Ancla y sella cada mensaje
                                      ▼
╔════════════════════════════════════════════════════════════════════════════╗
║  2. EL LENGUAJE Y LA LEY (`HEKT-NOVA` — Gramática Telegráfica)             ║
║  • Notación compacta de una línea (`[H::DOMINIO] clave=valor -> emit=ACTO`)║
║  • 8 dominios cerrados (`AGT`, `VER`, `AUD`, `ETH`, `ERR`, `DOC`, `HER`,   ║
║    `EPI`) con comprensión inmediata en lectores nuevos (85% Cold-Reader)   ║
╚═════════════════════════════════════╤══════════════════════════════════════╝
                                      │ Protege y verifica antes de actuar
                                      ▼
╔════════════════════════════════════════════════════════════════════════════╗
║  3. EL ESCUDO CRIPTOGRÁFICO Y DE CONTROL (Seguridad en Tiempo de Acto)     ║
║  • Identidad, Audiencia y Firma (`Ed25519` + subgrupo de torsión)          ║
║  • Anti-Repetición (`SqliteNonceStore` WAL / `RedisNonceStore`)            ║
║  • Delegación sin Deriva (`delegation_chain.py`: permisos solo decrecen)   ║
║  • Vinculación Ejecución <-> AgentCard (`card_sha256` + `skills`)          ║
║  • Bóveda Post-Cuántica anclada al Códice (`ML-KEM-768` + `ML-DSA-65`)     ║
╚═════════════════════════════════════╤══════════════════════════════════════╝
                                      │ Deja huella inmutable tras actuar
                                      ▼
╔════════════════════════════════════════════════════════════════════════════╗
║  4. EL LIBRO DE TESTIGOS Y PUENTES AL EXTERIOR (Memoria e Interoperabilidad)║
║  • Libro Inmutable (`witness_ledger.jsonl` + `key_history.py`):            ║
║    - Lo no comprobado se apunta como `"not checked"` (nunca se presume).   ║
║    - Lo comprobado se añade como `"verified"` o `"failed"` sin borrar nada.║
║    - Los conflictos se aíslan como `"anomaly"` sin reescribir el pasado.   ║
║    - Las revocaciones futuras no invalidan firmas pasadas válidas en `ts`. ║
║  • Puentes Universales: MCP (`hekt-mcp`), A2A (`#2536`, `#2472`, `#2517`), ║
║    AER-1 (`draft-zambo-aer1-26`) y Sidecar HTTP (`hekt-proxy` + `--shadow`)║
╚════════════════════════════════════════════════════════════════════════════╝
```

---

## 2. Los Cinco Pilares de Confianza Entre Agentes (Modelo A2A)

1. **Identidad y Audiencia (`hekt_external_verifier.py`):** Cada mensaje de alto impacto exige clave registrada (`kid`), audiencia exacta (`aud`), ventana temporal acotada (`ts`) y firma `Ed25519` validada contra puntos de torsión.
2. **Autorización y Delegación sin Deriva (`hekt_nova/delegation_chain.py`):** En cadenas multi-salto (`Orquestador -> Auditor -> Ejecutor`), cada salto firma el resumen del anterior (`parent_sha256`) y solo puede mantener o recortar permisos (`SCOPE_ESCALATION_REJECTED`).
3. **Historial de Claves No Retroactivo (`hekt_nova/key_history.py`):** Evalúa cada firma según el estado de la clave en el instante `ts` de emisión, preservando auditorías históricas válidas tras una revocación posterior y reportando compromisos sin anclaje externo como `"not checked"`.
4. **Registro Inmutable y Recibos `AER-1` (`hekt_nova/aer1_adapter.py`):** Traduce cada entrada del libro de testigos al ciclo de vida abierto de `AER-1` (`"not checked"`, `"verified"`, `"failed"`, `"anomaly"`) sin alterar nunca registros previos.
5. **Vinculación Determinista Ejecución ↔ `AgentCard` (`hekt_nova/a2a_bridge.py`):** Enlaza cada ejecución registrada al resumen canónico de la tarjeta pública del agente (`card_sha256`) y valida que la habilidad invocada (`skill`) esté declarada en ella (`UNDECLARED_CARD_SKILL`).

---

## 3. Cómo Adoptar `HEKT-NOVA` en Sistemas A2A Existentes (3 Modos)

### Modo 1 · Cero Código ("El Guardián en la Puerta" — `hekt-proxy`)
Ideal para sistemas ya desplegados en producción sin modificar una sola línea de los agentes:
1. **Fase Sombra (`--shadow`):** `hekt-proxy` deja pasar el tráfico heredado mientras audita en segundo plano y exporta recibos `AER-1` en `GET /audit/aer1`.
2. **Migración progresiva:** Se activan las claves `Ed25519` agente por agente hasta llegar a cero anomalías.
3. **Corte Fail-Closed:** Se retira `--shadow` y cualquier mensaje sin firma, repetido o con escalada de permisos recibe `403 Forbidden` antes de llegar al agente.

### Modo 2 · Enchufe Directo en Python o TypeScript (3 líneas)
Para agentes nuevos en **Python** (`LangGraph`, `CrewAI`, `AutoGen`) o **TypeScript / Node.js**:
- El emisor firma sus tareas con `SignedAgentEmitter` o `emit_card_bound_a2a_message`.
- El receptor protege su lógica con `@hekt_require_verified_input` (Python) o `withHektNova` (TypeScript), bloqueando cualquier instrucción no verificada antes de que el modelo de IA la procese.

### Modo 3 · Bóveda Post-Cuántica Soberana (`ML-KEM-768` + `ML-DSA-65`)
Para redes críticas que requieren resistencia frente a ataques futuros de computación cuántica:
- Usa `e2e_vault_pipeline.py` y `pqc_cipher.py` (`encrypt_with_codex` / `decrypt_with_codex`), combinando intercambio de claves híbrido **X25519 + ML-KEM-768** y doble firma **Ed25519 + ML-DSA-65** anclada al `CODEX_CINEMA_MANIFEST.json`.
