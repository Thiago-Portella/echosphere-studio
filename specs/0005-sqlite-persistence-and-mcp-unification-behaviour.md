# Behaviour Spec 0005: Comportamento Observável da Persistência SQLite (`data/echosphere.db`) Unificada ao Servidor MCP (`logs/telemetry.db`)

## Exemplo Concreto de Uso (Aprovado pelo Humano)

```python
from pathlib import Path
from backend.storage import (
    SqliteConnectionManager,
    SqliteProjectRepository,
    SqliteSnapshotRepository,
    SqliteAppKvRepository,
    JsonToSqliteMigrator,
)
from backend.services.dpapi_vault import save_api_key_to_sqlite, load_api_key_from_sqlite
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository

base_dir = Path("t:/codigos/echosphere-studio")
conn_mgr = SqliteConnectionManager(base_dir / "data" / "echosphere.db")
conn_mgr.ensure_schema()

# 1. Migração idempotente de JSON para data/echosphere.db
migrator = JsonToSqliteMigrator(base_dir=base_dir, conn_mgr=conn_mgr)
report = migrator.migrate_all(cleanup_legacy_files=True)
assert report["ok"] is True

# 2. Cofre DPAPI persistido diretamente na tabela app_config do SQLite
kv_repo = SqliteAppKvRepository(conn_mgr)
enc_token = save_api_key_to_sqlite(kv_repo, "sk_test_1234567890abcdef")
assert enc_token.startswith("dpapi:v1:") or enc_token.startswith("b64:")
assert load_api_key_from_sqlite(kv_repo) == "sk_test_1234567890abcdef"

# 3. Servidor MCP inspeciona projetos, snapshots Undo/Redo, cache ElevenLabs e DPAPI via SQL read-only
mcp_repo = TelemetrySqliteRepository(base_dir)
save_state = mcp_repo.inspect_project_and_saves_readonly()
assert save_state["storage_engine"] == "SQLITE_WAL"
assert save_state["vault_status"]["uses_dpapi"] is True
assert save_state["vault_status"]["has_plaintext_leak"] is False
assert len(save_state["projects"]) >= 1
```

---

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Migração Automática e Hidratação dos Projetos Reais no `data/echosphere.db`
- **Dado (Given):** Projetos `.echo.json`, backups em `data/autosave_backups/`, configurações em `data/*.json` e metadados `assets/elevenlabs_cache/*.json`.
- **Quando (When):** `JsonToSqliteMigrator.migrate_all(cleanup_legacy_files=True)` é executado na inicialização.
- **Então (Then):** Todos os projetos, cenas, falas, eventos ancorados, backups, presets VST, rascunhos de UI, configurações e metadados de cache são gravados em `data/echosphere.db` (modo WAL), os arquivos `.json` legados são removidos após verificação e todos os arquivos `.wav` permanecem intactos.

### Cenário 2: Histórico `Undo/Redo` Persistente Entre Sessões (`project_snapshots`)
- **Dado (Given):** Um projeto aberto onde o usuário realiza mutações (gerando entradas `UNDO` na memória e na tabela `project_snapshots`).
- **Quando (When):** O aplicativo é reiniciado ou o usuário alterna para outro projeto e retorna.
- **Então (Then):** As pilhas `undo_stack` e `redo_stack` daquele projeto são restauradas de `project_snapshots` permitindo `Ctrl+Z` e `Ctrl+Y` imediatamente.

### Cenário 3: Cofre DPAPI na Tabela `app_config` e Auditoria `DPAPI_VAULT_GUARD`
- **Dado (Given):** Uma chave da API ElevenLabs configurada pelo usuário ou migrada de `data/elevenlabs_config.json`.
- **Quando (When):** `save_api_key_to_sqlite` ou a migração automática é executada.
- **Então (Then):** A tabela `app_config` (`config_key = 'elevenlabs_config'`) armazena apenas `"dpapi_encrypted_key"` criptografado via Windows DPAPI, sem `"api_key"` em texto plano, e a tool MCP `inspect_save_state` / `audit_acoustic_packs` reporta `uses_dpapi=True` e `has_plaintext_leak=False`.

### Cenário 4: Consultas SQL Cruzadas do Servidor MCP (`inspect_save_state`, `inspect_cartridge_state` e `reconstruct_bug_marker`)
- **Dado (Given):** Projetos, falas, eventos ancorados e snapshots `Undo/Redo` gravados em `data/echosphere.db`, e eventos/marcadores `F12` gravados em `logs/telemetry.db`.
- **Quando (When):** O agente invoca `inspect_save_state`, `inspect_cartridge_state` (mesmo com o app offline) ou `reconstruct_bug_marker` no Servidor MCP.
- **Então (Then):** O Servidor MCP consulta `data/echosphere.db` em modo somente-leitura (`mode=ro`), retornando a lista de projetos com contagens de cenas/falas/snapshots, o estado completo do último projeto ativo e o enriquecimento do marcador `F12` com o resumo relacional do banco `data/echosphere.db`.

### Cenário 5: Telemetria 100% SQLite WAL (Zero `.jsonl` em `logs/`)
- **Dado (Given):** O serviço `AgentTelemetryService` ativo registrando eventos de teclado, fala do NVDA, HTTP e marcadores `F12`.
- **Quando (When):** Eventos são emitidos durante o uso ou nos testes automatizados.
- **Então (Then):** Todos os eventos são gravados atomicamente em `logs/telemetry.db` com mascaramento de credenciais (`sk_`, `sk-`, `xi-`, `AIza`), nenhum arquivo `.jsonl` (`session_*.jsonl` ou `latest_session.jsonl`) é criado ou deixado em `logs/`, e `get_session_events()` / `get_log_text()` consultam diretamente o SQLite.

### Cenário 6: Coleta de Lixo de Takes Órfãos (`MediaConsolidator.purge_orphan_takes`) via SQLite
- **Dado (Given):** Arquivos `take_*.wav` em `assets/audio/`, sendo alguns referenciados por falas ou snapshots de `Undo/Redo` salvos em `data/echosphere.db` e outros órfãos.
- **Quando (When):** `purge_orphan_takes` é executado.
- **Então (Then):** O consolidador consulta `dialogue_lines`, `scene_events` e `project_snapshots` em `data/echosphere.db`, preservando 100% dos `.wav` referenciados por qualquer projeto ou snapshot no banco e removendo apenas os `.wav` verdadeiramente órfãos.
