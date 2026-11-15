# Tech Spec 0005: Arquitetura Interna da Unificação SQLite (`data/echosphere.db` + `logs/telemetry.db`)

- **Status:** Accepted
- **Data:** 2026-11-10

## 1. Decisões Técnicas Congeladas
- **Decided:** Topologia Tri-Banco SQLite WAL:
  1. `data/echosphere.db`: 11 tabelas relacionais (`projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`, `project_snapshots`, `elevenlabs_cache_meta`, `fx_chain_presets`, `ui_drafts`, `app_config`) com `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=15000;`.
  2. `logs/telemetry.db`: 5 tabelas relacionais (`telemetry_sessions`, `telemetry_events`, `telemetry_perf_samples`, `telemetry_bug_snapshots`, `telemetry_mcp_commands`) e 4 índices em modo WAL, operando sem gerar arquivos `.jsonl` em `logs/`.
  3. `data/sfx_catalog.db`: catálogo FTS5 de efeitos sonoros.
- **Decided:** Todos os módulos novos de `backend/storage/` e `mcp/telemetry_server/` respeitam estritamente o teto de `<= 250` linhas, declaram `# Role:` nas 10 primeiras linhas e não utilizam nomes proibidos (`utils`, `helpers`, `common`, `shared`, `misc`).

## 2. Mapa de Módulos da Unificação (`<= 250` Linhas para Módulos Novos)

| Caminho no Repositório | Papel (`Role`) | Teto | Responsabilidade Única |
| :--- | :--- | :--- | :--- |
| `backend/storage/__init__.py` | `port` | `<= 250` | Fachada de exportação da camada de persistência SQLite |
| `backend/storage/sqlite_connection.py` | `adapter` | `<= 250` | Gerenciador de conexões SQLite WAL, pragmas, locks e DDL das 11 tabelas e índices de `data/echosphere.db` |
| `backend/storage/project_serializer.py` | `policy` | `<= 250` | Serialização e desserialização pura e determinística entre `ProjectModel` e linhas relacionais + `structural_hash` |
| `backend/storage/project_repository.py` | `adapter` | `<= 250` | CRUD transacional nas 6 tabelas de projeto (`projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`) |
| `backend/storage/snapshot_repository.py` | `adapter` | `<= 250` | Persistência de backups rotativos (`BACKUP`) e pilhas de `Undo/Redo` (`UNDO`/`REDO`) em `project_snapshots` |
| `backend/storage/app_kv_repository.py` | `adapter` | `<= 250` | Persistência de `app_config` (`last_project`, `sfx_config`, `elevenlabs_config`), `fx_chain_presets`, `ui_drafts` e `elevenlabs_cache_meta` |
| `backend/storage/json_to_sqlite_migrator.py` | `service` | `<= 250` | Migração automática, idempotente e verificada de `.echo.json`, backups, `data/*.json` (com DPAPI) e cache ElevenLabs para `data/echosphere.db` |
| `backend/services/dpapi_vault.py` | `adapter` | `<= 250` | Criptografia Windows DPAPI (`dpapi:v1:<b64>`) com leitura/gravação direta em `app_config` do SQLite e migração de arquivos legados |
| `backend/services/media_consolidator.py` | `service` | `<= 250` | Consolidação de mídias e expurgo de takes órfãos consultando `dialogue_lines`, `scene_events` e `project_snapshots` em `data/echosphere.db` |
| `backend/services/agent_telemetry.py` | `service` | `<= 250` | Fachada de telemetria gravando 100% em `logs/telemetry.db` (zero `.jsonl`), expondo leitura SQLite de eventos para diagnósticos e testes |
| `mcp/telemetry_server/sqlite_repository.py` | `adapter` | `<= 250` | Consultas SQLite `mode=ro` sobre `logs/telemetry.db` e `data/echosphere.db` (cruzando sessões, eventos, `F12`, projetos, snapshots, cache e cofre DPAPI) |
| `mcp/telemetry_server/engine_bridge.py` | `adapter` | `<= 250` | Ponte IPC (`127.0.0.1:8766`) com carregamento offline direto de `data/echosphere.db` via `SqliteProjectRepository` |
