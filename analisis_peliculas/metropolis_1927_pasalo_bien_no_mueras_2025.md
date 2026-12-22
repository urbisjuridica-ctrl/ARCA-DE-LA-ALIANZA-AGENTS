# Auditoría Hermenéutica y Estructural: *Metrópolis* (1927) × *Pásalo bien, no mueras* (2025)

```text
[H::AGT] agent=hekt_nova_auditor | proto=HEKT-NOVA-v3.0.7 | mode=CLAIM_VS_CHECK -> emit=INIT_FILM_SYNTHESIS
[H::HER] work_primary="Metropolis (1927)" | work_parallel="Pasalo bien, no mueras (2025)" | seg1_anchor=NEGRA_NUEVA_ACHAMOTH(MARIA_ROBOTICA) | seg2_tomb=NEGRA_VIEJA_ACHAMOTH(HEL) | seg3_syzygy=CRISTO(FREDER)+DEMIURGO(ROTWANG)+HEKET_BARBELO(MARIA) | witness=ARQUITECTO(JOH_FREDERSEN) -> emit=RECORD_HERMENEUTIC_CLAIM
[H::VER] format=SPLIT_SCREEN_SYNC | duration=01:35 | segments=3 | overlays=2 | artifact=analisis_peliculas/metropolis_1927_pasalo_bien_no_mueras_2025.md -> emit=VERIFY_VISUAL_STRUCTURE
[H::AUD] claim_vs_check=ENFORCED | receipt_std=AER1_DRAFT26 | metadata_hash=sha256:6e996737b34bc5bb09c8252fa54a0ab1de016a0f24740089047a1df639e5d39d | ledger=witness_ledger.jsonl -> emit=SEAL_WITNESS
[H::END] status=SEALED | policy=FAIL_CLOSED | commit=31990f1 -> emit=COMPLETE
```


```text
[H::AGT] agent=hekt_nova_auditor | proto=HEKT-NOVA-v3.0.7 | mode=CLAIM_VS_CHECK -> emit=SEAL_FILM_AUDIT
[H::HER] work_primary="Metropolis (1927)" | work_parallel="Pasalo bien, no mueras (2025)" | claim_type=HERMENEUTIC_DECODING -> emit=RECORD_CLAIM
[H::VER] visual_sync=CONFIRMED | split_screen_segments=3 | overlays_extracted=2 -> emit=VERIFY_VISUAL_TRACE
[H::AUD] claim_vs_check=SEPARATED | status=WELL_FORMED_CLAIM | note=INTERPRETATIVE_MAPPING_NOT_CRYPTO_PROOF -> emit=COMMIT_WITNESS
[H::END] verdict=AUDITED_WITH_SEPARATION | policy=FAIL_CLOSED -> emit=COMPLETE
```

## 1. Correspondencia Simbólica Declarada (`[H::HER]` — Claim)

| Elemento / Personaje en *Metrópolis* (1927) | Arquetipo Decodificado | Función en la Secuencia Paralela (*Pásalo bien, no mueras*, 2025) |
| :--- | :--- | :--- |
| **María Robótica** | **Negra Nueva Achamoth** | Anclaje inicial y disolución en el fuego frente a la comunidad (`00:00–00:18`). |
| **Hel (Tumba de María)** | **Negra Vieja Achamoth** | Separación de la cámara subterránea hacia la ascensión vertical (`00:19–00:45`). |
| **María (humana)** | **Heket Barbelo** | Eje mediador entre el plano subterráneo y la cima de la catedral. |
| **Freder** | **Cristo** | Ascenso y confrontación en el vértice superior (`00:46–01:35`). |
| **Rotwang** | **Demiurgo** | Oposición en la azotea y caída final en la realización de la Sizigia. |
| **Joh Fredersen** | **Arquitecto** | Testigo externo de la alineación final entre Cristo, Demiurgo y Heket. |

## 2. Separación Estructural (`[H::AUD]` — Check)

- **Evidencia visual verificada:** Montaje sincronizado en pantalla dividida (`01:35`) con dos bloques de texto superpuestos (`00:00–00:45` y `00:46–01:35`).
- **Regla de integridad:** La lectura hermenéutica (`[H::HER]`) se conserva íntegra como declaración simbólica del Arca, separada de la verificación criptográfica determinista (`[H::AUD]`).
