# Tech Spec 0014: Arquitetura de Blindagem das 4 Ondas

## 1. Decisões Técnicas Congeladas (`**Decided**`)
- **Decided (Onda 1 — Repositórios e Serialização):**
  - `SqliteProjectRepository` expõe consulta exata sem `LIKE` (`load_project_exact` / `project_exists_exact`) para ingestão e checagem de colisão.
  - `SqliteSnapshotRepository.prune_orphan_backups` filtra apenas `kind = 'BACKUP'`, avalia `(slug not in valid_slugs) AND (project_id not in valid_project_ids)` quando `valid_project_ids` for informado, e ordena/rotaciona backups por `project_id`.
  - `project_serializer.py` usa `raw_val is None` (nunca `or 800`) para preservar `spillover_tail_ms = 0`, valida campos em `__scene_acoustics__`, `__event_surgical__` e `__line_overrides__` contra os schemas dos modelos e ignora chaves desconhecidas ao construir `StemBusConfig`.
  - `JsonToSqliteMigrator` preserva registros mais novos já presentes no SQLite (`modified_at`) e `AppKvRepository.replace_user_fx_presets` deduplica por `id`.
- **Decided (Onda 1 — Mídia, `.echopack` e Hidratação):**
  - `MediaConsolidator.purge_orphan_takes` conecta via `Path.as_uri() + "?mode=ro"` com `timeout=5.0`, propaga erro abortando a operação em caso de exceção na consulta SQLite, coleta `Scene.custom_ir_path` além de falas/tracks/eventos e move órfãos para `assets/audio/_trash_orphans/<timestamp>/`.
  - `echopack_archive_service.import_portable_echopack` inclui `VoiceTrack.unaligned_audio_path`, gera novo `id`/`slug` em colisão via `project_service.project_repo`, persiste sem chamar métodos inexistentes e atualiza `current_project_path` e `last_project`.
  - `AppState.push_undo` aceita `snapshot_override: Optional[Dict[str, Any]] = None` mantendo retrocompatibilidade com chamadas de 1 argumento.
  - `ElevenLabsService.hydrate_project_from_cache` protege qualquer fala com `audio_path` existente em `assets/audio/` ou no disco, `is_recorded=True` ou `generation_source == "SEGMENT_SPLICE"`, e normaliza tags `[...]` no texto antes do pareamento.
- **Decided (Onda 1 — Telemetria e Diagnóstico):**
  - `telemetry_models.mask_api_key_str` usa `(?<![a-zA-Z0-9])` antes dos prefixos sensíveis.
  - `AgentTelemetryService` normaliza `nvda_spoken_text` a partir de `details["spoken_text"]` antes de gravar e no resumo/marcador `F12`; `diagnostics_policy` correlaciona `KEY_PRESS` com `SCREEN_READER_OUTPUT` em janela temporal curta e checa `SCRIPT` para a tecla `P`.
  - `TelemetryIpcBridge` calcula `Content-Length` sobre `bytes` UTF-8 codificados e retorna `404 Not Found` quando a rota não existir.
  - `SqliteTelemetryRepository` verifica `db_path.exists()` antes de abrir conexões de consulta read-only.
- **Decided (Ondas 2, 3 e 4):**
  - Toda nova alteração das Ondas 2–4 obedecerá às decisões congeladas em `specs/0014-studio-hardening-and-integrity-proposal.md`, ao limite de `<= 250` linhas para novos arquivos, cabeçalhos `# Role:` alinhados com `docs/ARCHITECTURE.md` e registro em `EchosphereStudio.spec` se novos módulos forem criados.

## 2. Mapa de Módulos Afetados na Onda 1 (Sem Colisão de Autores)

| Módulo | Papel (`Role`) | Dono no `/swarm` (Onda 1) | Responsabilidade na Onda 1 |
| :--- | :--- | :--- | :--- |
| `backend/storage/project_repository.py` | `adapter` | `storage-fixer` | Busca exata sem `LIKE` para evitar colisão por substring |
| `backend/storage/snapshot_repository.py` | `adapter` | `storage-fixer` | Proteção de `UNDO`/`REDO` no prune e rotação por `project_id` |
| `backend/storage/project_serializer.py` | `policy` | `storage-fixer` | Preservação de `spillover_tail_ms=0` e deserialização defensiva |
| `backend/storage/json_to_sqlite_migrator.py` | `service` | `storage-fixer` | Impedir downgrade de projeto mais novo no SQLite |
| `backend/storage/app_kv_repository.py` | `adapter` | `storage-fixer` | Deduplicação de presets de cadeia FX por ID |
| `backend/services/project_service.py` | `service` | `storage-fixer` | Quarentena segura de `.echo.json` em conflito e passagem de `valid_project_ids` |
| `backend/services/echopack_archive_service.py` | `service` | `media-cache-fixer` | Correção de `save_project_model`, colisão de ID, `unaligned_audio_path` |
| `backend/services/media_consolidator.py` | `service` | `media-cache-fixer` | Aborto em falha SQLite, lixeira `_trash_orphans`, `custom_ir_path` e paths relativos |
| `backend/main.py` | `controller` | `media-cache-fixer` | Instanciar `MediaConsolidator` nas rotas e `snapshot_override` em `push_undo` |
| `backend/services/elevenlabs_service.py` | `service` | `media-cache-fixer` | Proteção de takes editados/gravados e strip de `[tags]` em `hydrate_project_from_cache` |
| `backend/services/telemetry_models.py` | `value` | `telemetry-fixer` | Regex `mask_api_key_str` com fronteira alfanumérica |
| `backend/services/agent_telemetry.py` | `service` | `telemetry-fixer` | Preenchimento de `nvda_spoken_text` e correção de `_handle_ipc_command` |
| `backend/services/telemetry_ipc_bridge.py` | `adapter` | `telemetry-fixer` | `Content-Length` em bytes UTF-8, HTTP 404 e bind seguro |
| `mcp/telemetry_server/diagnostics_policy.py` | `policy` | `telemetry-fixer` | Correlação temporal `KEY_PRESS` + `SCREEN_READER_OUTPUT` e painel `SCRIPT` |
| `mcp/telemetry_server/sqlite_repository.py` | `adapter` | `telemetry-fixer` | Impedir criação acidental de DB em leitura e sinalizar cross-session |
