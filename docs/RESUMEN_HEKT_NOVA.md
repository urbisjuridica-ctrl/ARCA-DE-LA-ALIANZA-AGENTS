# Resumen Ejecutivo y Técnico: HEKT-NOVA (`v3.6.0`)

- **Licencia:** MIT
- **Paquetes publicados:** PyPI (`hekt-nova==3.6.0`) · npm (`@arca-agents/hekt-nova@3.6.0`)
- **Repositorio:** `urbisjuridica-ctrl/ARCA-DE-LA-ALIANZA-AGENTS`

---

## 1. Propósito y problema que resuelve

**HEKT-NOVA** es una capa de atestación criptográfica, protección anti-repetición (*anti-replay*) y auditoría inmutable diseñada para agentes de IA que interoperan mediante los protocolos **A2A (*Agent2Agent*)** y **MCP (*Model Context Protocol*)**.

Mientras que los protocolos de transporte estándar autentican la conexión entre agentes, no demuestran criptográficamente qué ocurrió durante la ejecución: un agente puede afirmar que completó una tarea sin haberla ejecutado, reenviar un mensaje antiguo o alterar los resultados tras la entrega. HEKT-NOVA actúa como testigo verificable (*Witness Layer*) entre emisores y receptores.

---

## 2. Arquitectura y capacidades principales (`v3.6.0`)

1. **Identidad y firma criptográfica (`Ed25519` + `RFC 8785 JCS`):**
   - Canoniza los mensajes en JSON determinista (`JCS`), los firma con **Ed25519** y verifica su autenticidad sin conexión (*offline*) mediante `trust_bundle.json` y rotación histórica de claves (`KeyHistoryStore`).
   - Soporta sobres nativos (`HEKTEnvelope`) y firmas **JWS** estándar para *Agent Cards* A2A.
2. **Defensa anti-repetición y control en el límite de ejecución (*Fail-Closed*):**
   - Bloquea mensajes duplicados o caducados con almacenamiento persistente en **SQLite** o **Redis** (`hekt_nova/anti_replay.py`).
   - Reevalúa en el instante previo a la ejecución (`verify_dispatch_boundary`) que la autorización (`grant_id`), la clave (`kid`) y la revisión sigan vigentes y no hayan sido revocadas en vuelo.
3. **Libro mayor encadenado por SHA-256 (`witness_ledger.jsonl`):**
   - Registra cada evento en modo *append-only* enlazando cada fila con el *hash* de la anterior (`prev_hash` -> `row_hash`).
   - Separa en dos planos lo que el agente **afirma** (`Claim`) de lo que el verificador **comprueba** (`Check`), distinguiendo entre afirmaciones sin verificar (`UNRECONCILED_CLAIM`), confirmadas (`MATCH`) o contradictorias (`MISMATCH` / `CONFLICT`).
4. **Conformidad verificada con AER-1 (`draft-zambo-aer1`, esquema `0.4`):**
   - Proyecta las filas del *ledger* en recibos estándar **AER-1** (`hekt_nova/aer1_adapter.py`), validados de forma independiente frente al *kit* de conformidad en sus tres estados (`"not checked"`, `"verified"` y `"verification failed"`).
5. **Despliegue multi-interfaz (Python + TypeScript):**
   - **Python (`hekt-nova==3.6.0`):** `hekt-a2a-server` (servidor A2A con *Agent Card* firmada), `hekt-mcp` (servidor MCP con herramientas de auditoría y exportación AER-1), `hekt-proxy` (sidecar HTTP con `GET /audit/aer1`) y verificadores CLI (`hekt-verify`, `hekt-verify-receipt`).
   - **TypeScript (`@arca-agents/hekt-nova@3.6.0`):** SDK de verificación con paridad de vectores criptográficos frente a Python.
