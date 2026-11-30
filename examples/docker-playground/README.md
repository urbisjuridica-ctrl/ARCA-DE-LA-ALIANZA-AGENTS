# HEKT-NOVA v3.0.4 + A2A Transparent Sidecar Playground

Levanta en 1 comando un servidor A2A legacy sin modificar (`legacy-a2a-agent:8000`) blindado delante por **`hekt-proxy`** (`localhost:8788`) con verificación criptográfica *fail-closed* (`Ed25519 + SHA-256 + SqliteNonceStore`):

```bash
cd examples/docker-playground
HEKT_TRUSTED_KID=demo-k1 HEKT_TRUSTED_PUBKEY=<tu_clave_publica_ed25519_hex> docker compose up --build
```

* Cualquier `POST http://localhost:8788/a2a` sin firma válida, con audiencia distinta de `a2a-prod` o con `nonce` repetido recibe **HTTP 403 `HEKT_SIDECAR_FAIL_CLOSED`** antes de llegar al agente legacy.
