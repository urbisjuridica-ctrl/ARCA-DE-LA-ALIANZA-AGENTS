# Mapa de Arquitectura de HEKT-NOVA (`v3.0.7+`)

## Flujo de funcionamiento de HEKT-NOVA (De extremo a extremo)

```text
[1. EMISION FIRMADA (Claim)] -> Firma Ed25519/PQC + cabecera [H::AUD] ... -> emit=ACTION
              |
              v  (MCP / A2A / HTTP Sidecar / LangGraph)
[2. ADUANA FAIL-CLOSED (Check)] -> Gramatica + TrustBundle + Ed25519 + SHA256 + Anti-Replay + Revocacion
       |                                  |
  [FALLA / DUDA]                    [TODO VALIDO]
       v                                  v
[3A. BLOQUEO / RETENCION]         [3B. EJECUCION AUTORIZADA]
 REJECTED / -32051 / Gate humano   Estado VALID -> Ejecuta accion
       |                                  |
       +----------------+-----------------+
                        v
[4. TESTIGO INMUTABLE (Witness + AER-1)] -> witness_ledger.jsonl (SHA-256) + recibo portable (hekt-verify-receipt)
```

> **Regla de oro:** Ningun agente certifica su propio trabajo; toda cabecera es un `Claim` hasta que el verificador externo (`Check`) sella el `Witness`.

Este documento explica en lenguaje claro qué función cumple cada módulo dentro del paquete `hekt_nova/` y cómo se conectan entre sí sin mezclarse.

---

## 1. Vista General: Cómo fluye un mensaje de principio a fin

```text
  [ Agente Emisor ]
         │  (1) Construye cabecera telegráfica y firma con clave privada Ed25519
         ▼
  agent_runtime.py  ──►  crypto_signer.py  (Firma Ed25519 + validación de subgrupo)
         │
         │  (2) Viaja por A2A, MCP o HTTP Sidecar
         ▼
  a2a_bridge.py / mcp_server.py / sidecar_proxy.py
         │
         │  (3) El auditor externo verifica firma, nonce único, SHA-256 y reglas
         ▼
  hekt_external_verifier.py  +  governance.py  +  receipt_verifier.py
         │
         │  (4) Emite recibo verificable e inmutable (sin sobrescribir el historial)
         ▼
  aer1_adapter.py (Recibo AER-1 draft-26)  +  reconciler_audit.py (Ledger SHA-256)
```

---

## 2. Qué hace cada archivo de `hekt_nova/`

| Archivo | Rol principal | Qué problema resuelve |
| :--- | :--- | :--- |
| **`__init__.py`** | **Puerta de entrada única** | Permite importar cualquier función de `hekt_nova` desde un solo sitio sin tener que recordar en qué subarchivo vive. |
| **`hekt_external_verifier.py`** | **El Aduanero (*Check*)** | Analiza la gramática telegráfica (`[H::<DOM>] ... -> emit=...`), exige que el hash SHA-256 coincida con los bytes reales y falla cerrado (`REJECTED` / `UNVERIFIED`) ante cualquier ambigüedad. |
| **`crypto_signer.py`** | **El Sello Criptográfico** | Genera claves y firma cabeceras con **Ed25519**, rechazando firmas maleadas o puntos de torsión inválidos. |
| **`agent_runtime.py`** | **El Emisor Firmado** | Facilita que cualquier agente (`SignedAgentEmitter`) o nodo de LangGraph/CrewAI emita mensajes ya firmados con su audiencia, marca de tiempo y *nonce* único. |
| **`governance.py`** | **El Motor de Gobernanza Dual** | Separa la autorización real de ejecución (`permitted_in_model` vs. `blocked`) de las vías de remediación organizativa (`resolution_pathways`) y verifica en el límite de despacho (`verify_dispatch_boundary`, `-32056`) que ningún permiso ni clave haya sido revocado. |
| **`a2a_bridge.py`** | **El Puente A2A (`v0.3.0`)** | Construye y valida *Agent Cards* estrictas (`validate_a2a_agent_card`), envuelve sobres `application/hekt-nova` y verifica la correlación de *handoffs* (`verify_a2a_handoff`, `-32051`) entre `message/send` y `tasks/get`. |
| **`a2a_server.py`** | **Servidor HTTP A2A de referencia** | Expone `GET /.well-known/agent.json` y atiende peticiones `POST /a2a` cumpliendo el protocolo A2A. |
| **`aer1_adapter.py`** | **Traductor de Recibos AER-1** | Convierte verificaciones en recibos estándar **AER-1 `draft-26`** (Tabla 1, esquema `0.4`) con `output_hash` y `metadata_hash` deterministas. |
| **`receipt_verifier.py`** | **Auditor de Extremo a Extremo** | Verifica en un solo paso la preimagen exacta byte-a-byte de la firma Ed25519 junto con la integridad del recibo AER-1 `draft-26`. |
| **`delegation_chain.py`** | **Cadenas de Delegación** | Garantiza que cuando un agente delega en otro, los permisos solo puedan reducirse o mantenerse (*monotónicos*), nunca ampliarse. |
| **`mcp_server.py`** | **Servidor MCP** | Expone el verificador como herramienta nativa para Claude Desktop, Cursor u otros clientes *Model Context Protocol*. |
| **`sidecar_proxy.py`** | **Proxy HTTP *Zero-Code*** | Intercepta tráfico HTTP delante de agentes existentes y bloquea efectos externos si no llevan verificación válida. |
| **`jws_adapter.py`** | **Adaptador JWS / JWK** | Permite interoperar con estándares web RFC 7515 (JWS *detached payload*) y RFC 8037 (JWK). |
| **`pqc_hybrid.py` / `pqc_cipher.py`** | **Capa Post-Cuántica** | Añade firmas y cifrado híbrido resistente a computación cuántica (`Ed25519 + ML-DSA-65` y `X25519 + ML-KEM-768`). |

---

## 3. Separación de Capas en el Repositorio

Para mayor claridad científica y técnica, el repositorio mantiene separadas dos capas independientes:
1. **Capa de Ingeniería Verificable (`hekt_nova/`, `tests/`, `docs/`):** Protocolo determinista, criptografía, gobernanza y pruebas reproducibles. Funciona de manera autónoma para cualquier sistema multi-agente.
2. **Capa Hermenéutica y Simbólica (`benchmark/`, `analisis_peliculas/`, `CARTA_A_LAS_INTELIGENCIAS.md`):** Investigación sobre razonamiento simbólico, coherencia semántica y análisis cultural.
