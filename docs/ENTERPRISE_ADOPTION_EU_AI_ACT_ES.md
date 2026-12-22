# Guía Rápida de Adopción Empresarial y Soporte al Art. 12 del Reglamento de IA de la UE (EU AI Act)

**HEKT-NOVA** proporciona una capa transversal de atestación criptográfica *fail-closed*, control *anti-replay* distribuido y registro de auditoría *append-only* diseñada para sistemas multi-agente en producción (MCP, A2A y APIs HTTP).

> **Aviso de alcance normativo:** HEKT-NOVA es una herramienta técnica de ingeniería de trazabilidad y control. Facilita la generación de evidencia técnica verificable para el cumplimiento operativo, sin constituir por sí sola certificación legal ni asesoramiento jurídico.

---

## 1. Mapeo Técnico frente al Art. 12 del Reglamento de IA de la UE (Record-Keeping)

El **Artículo 12** exige que los sistemas de IA de alto riesgo incorporen capacidades de registro automático de eventos (*logging*) a lo largo de su ciclo de vida para garantizar trazabilidad, supervisión humana y auditoría posterior:

| Requisito Operativo (Art. 12 EU AI Act) | Mecanismo en HEKT-NOVA | Módulo / Artefacto |
| :--- | :--- | :--- |
| **Trazabilidad automática de decisiones y eventos** | Separación estricta entre intención declarada (**Claim**) y ejecución real capturada externamente (**Check**) en un *ledger* encadenado por SHA-256 sin sobrescritura. | `reconciler_audit.py` + `witness_ledger.jsonl` |
| **Identificación inequívoca de versión y origen** | Firma criptográfica **Ed25519** (y perfil híbrido post-cuántico **ML-DSA-65**) por agente (`kid`), versión de política y rotación dinámica con caché TTL y revocación inmediata. | `crypto_signer.py` + `DynamicTrustBundle` (`trust_store.py`) |
| **Prevención de manipulación y repetición (*replay*)** | Almacén atómico de *nonces* de un solo uso para despliegue en nodo único (**SQLite WAL**) o clúster multi-réplica (**Redis `SET NX EX`**), con fallo cerrado (*fail-closed*). | `SqliteNonceStore` / `RedisNonceStore` (`nonce_store.py`) |
| **Supervisión humana efectiva (Art. 14) y control al despachar** | Bloqueo *fail-closed* de acciones sin aprobación humana válida, separación de funciones de auditoría y re-verificación puntual de permisos antes del despacho (`-32056`). | `governance.py` (`evaluate_governance`, `verify_dispatch_boundary`) |
| **Interoperabilidad de evidencia con auditores externos** | Emisión y verificación estructural en frío de recibos estándar **AER-1 (draft-26, Tabla 1)** con *hashes* canónicos de entrada, salida y metadatos. | `aer1_adapter.py` (`to_aer1_draft26_receipt`, `verify_aer1_draft26_receipt`) |

---

## 2. Tres Patrones de Despliegue Empresarial (de menor a mayor integración)

### Patrón A: *Sidecar* HTTP Transparente (*Zero-Code* — 5 minutos)
Ideal para proteger servicios existentes o *gateways* A2A/REST sin modificar el código de los agentes:

```bash
export HEKT_REDIS_URL="redis://redis-cluster.internal:6379/0"
hekt-proxy \
  --listen 0.0.0.0:8788 \
  --upstream http://127.0.0.1:8000 \
  --audience prod-agents \
  --kid custody-k3 \
  --pubkey <ED25519_PUB_HEX>
```
* **Resultado:** Bloquea cualquier petición no firmada, manipulada o repetida antes de alcanzar el *upstream* y expone `GET /audit/aer1` para extracción de recibos.

### Patrón B: Servidor Nativo MCP (`hekt-mcp`) para Herramientas Agénticas
Ideal para entornos basados en **Model Context Protocol** (Claude Desktop, Cursor, LangGraph):

```json
{
  "mcpServers": {
    "hekt-nova-verifier": {
      "command": "hekt-mcp",
      "env": { "HEKT_REDIS_URL": "redis://redis-cluster.internal:6379/0" }
    }
  }
}
```

### Patrón C: Middleware Programático Python / TypeScript con Rotación Dinámica de Claves
Ideal para orquestadores multi-agente con rotación periódica de claves (`JWKS` o `trust_bundle.json`) y revocación en tiempo real:

```python
from hekt_nova import DynamicTrustBundle, RedisNonceStore, verify_dispatch_boundary

trust = DynamicTrustBundle("https://idp.internal", ttl_seconds=60)
nonces = RedisNonceStore("redis://redis-cluster.internal:6379/0")

pub_hex = trust.get_public_key("agent-ops-k1")  # None si está revocada o desconocida (fail-closed)
```

---

## 3. Checklist Rápido de Paso a Producción

1. **Activar almacén distribuido:** Configurar `HEKT_REDIS_URL` para compartir estado *anti-replay* entre todas las réplicas.
2. **Configurar rotación y revocación:** Apuntar `DynamicTrustBundle` a un *endpoint* interno HTTPS con TTL corto (`60–300s`) y mantener `revoked_kids` actualizado.
3. **Preservar el *ledger* testigo:** Replicar `witness_ledger.jsonl` hacia almacenamiento inmutable (*WORM* / S3 Object Lock) para auditorías regulatorias.
4. **Habilitar verificación de despacho:** Invocar `verify_dispatch_boundary` antes de ejecutar cualquier efecto secundario externo aprobado en cola.
