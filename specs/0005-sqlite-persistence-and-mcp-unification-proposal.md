# Proposal 0005: Unificação da Persistência SQLite Relacional (`data/echosphere.db`) com o Servidor MCP de Telemetria (`logs/telemetry.db`)

- **Status:** Accepted
- **Data:** 2026-11-10

## 1. Contexto e Problema (Por quê)
Duas evoluções estruturais foram desenvolvidas em frentes complementares:
1. **Persistência SQLite Relacional de Aplicação e Projetos (`data/echosphere.db`):** Substituiu `projects/*.echo.json`, `data/autosave_backups/`, `data/*.json` e os `1.230+` arquivos `.json` de `assets/elevenlabs_cache/` por 11 tabelas relacionais em modo WAL (`projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`, `project_snapshots` para Backups e histórico `Undo/Redo` persistente, `elevenlabs_cache_meta`, `fx_chain_presets`, `ui_drafts` e `app_config`).
2. **Servidor MCP de Telemetria e Controle Ativo (`logs/telemetry.db` + `mcp/telemetry_server/`):** Fatiou o monolito de telemetria em módulos `<= 250` linhas e estruturou o banco `logs/telemetry.db` (5 tabelas e 4 índices) com 12 Tools, 5 Resources e 4 Prompts. Contudo, o servidor MCP ainda inspecionava arquivos legados `.echo.json` e `data/*.json` no disco, e a pasta `logs/` ainda mantinha `1.169` arquivos `session_*.jsonl` e `latest_session.jsonl`.

## 2. Condições de Sucesso
- **Decided:** Adotar a **Topologia Tri-Banco SQLite WAL** no workspace principal (`t:\codigos\echosphere-studio`):
  1. `data/echosphere.db` (11 tabelas relacionais de aplicação, projetos, snapshots/Undo-Redo, cache ElevenLabs e `app_config` com DPAPI);
  2. `logs/telemetry.db` (5 tabelas relacionais de telemetria MCP e 4 índices sub-5ms);
  3. `data/sfx_catalog.db` (índice FTS5 dos ~28 mil efeitos sonoros).
- **Decided:** Conectar o Servidor MCP (`mcp/telemetry_server/sqlite_repository.py` e `mcp/telemetry_server/engine_bridge.py`) diretamente ao `data/echosphere.db` em modo somente-leitura (`mode=ro` / `ATTACH DATABASE`), permitindo que `inspect_save_state`, `inspect_cartridge_state` e `reconstruct_bug_marker` consultem projetos, cenas, falas, eventos ancorados, pilhas de `Undo/Redo` (`project_snapshots`), metadados de alinhamento (`elevenlabs_cache_meta`) e status do cofre DPAPI (`app_config`) via SQL puro sem depender de arquivos `.json` no disco.
- **Decided:** Integrar `backend/services/dpapi_vault.py` para persistir `dpapi_encrypted_key` diretamente na tabela `app_config` (`config_key = 'elevenlabs_config'`) de `data/echosphere.db` (mantendo fallback de migração automática caso `data/elevenlabs_config.json` exista) e integrar `backend/services/media_consolidator.py` (`purge_orphan_takes`) para consultar `dialogue_lines`, `scene_events` e `project_snapshots` no SQLite ao proteger arquivos `.wav`.
- **Decided:** Migração 100% Pura para SQLite em `logs/` (Zero `.jsonl`): importar 100% das sessões históricas para `logs/telemetry.db`, eliminar a geração e os arquivos `logs/session_*.jsonl` e `logs/latest_session.jsonl`, e atualizar os testes para validarem diretamente em `logs/telemetry.db`.
- **Decided:** Preservar e restaurar no `data/echosphere.db` principal todos os 6 projetos reais do usuário (`roteiro-cuidado`, `zine-trabalho`, `o-cuidado-coletivo`, `a-ultima-frequencia-da-floresta`, `epopeia-das-sombras-final`, `conto-do-vento`) e seus snapshots rotativos.

## 3. Não-Objetivos (Out of Scope)
- Fusão física de `data/sfx_catalog.db` ou `logs/telemetry.db` dentro de `data/echosphere.db` (mantidos em arquivos `.db` separados para isolamento de lock WAL).
- Armazenamento de áudio binário `.wav` dentro do SQLite.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Fundir `logs/telemetry.db` e `data/echosphere.db` no mesmo arquivo físico — descartado porque a gravação contínua de telemetria (`KEY_PRESS`, `NVDA_SPOKEN`) disputaria o lock de escrita WAL com transações de salvamento de roteiro e snapshots de `Undo/Redo`.
- **Rejected:** Manter `logs/session_*.jsonl` e `logs/latest_session.jsonl` em paralelo ao `logs/telemetry.db` — descartado por decisão explícita no `/grill-me` para eliminar I/O redundante e proliferação de milhares de arquivos na pasta `logs/`.
- **Rejected:** Fazer o Servidor MCP consultar projetos apenas via HTTP/IPC — descartado porque consultas SQL `mode=ro` sobre `data/echosphere.db` funcionam em `< 2ms` mesmo quando o aplicativo gráfico está fechado.
