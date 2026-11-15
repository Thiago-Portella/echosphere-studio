# Spec 0004 (Tech): Arquitetura Interna, Esquema SQLite WAL e Fatiamento Modular (< 250 Linhas)

- **Status:** Accepted
- **Data:** 2026-11-10

## 1. Mapa de Módulos e Responsabilidades (`<= 250` Linhas)

| Caminho no Repositório | Papel (`Role`) | Teto | Responsabilidade Única |
| :--- | :--- | :--- | :--- |
| `backend/services/telemetry_models.py` | `value` | `<= 250` | Modelo `DiagnosticEvent`, sanitizador universal (`mask_api_key_str`, `sanitize_secrets_in_data`) e fábrica de envelopes MCP |
| `backend/services/telemetry_sqlite_store.py` | `adapter` | `<= 250` | Banco `logs/telemetry.db` em modo WAL (`PRAGMA foreign_keys=ON`), 5 tabelas, 4 índices, gravação de eventos/snapshots/perf/comandos e retenção protegendo `F12` |
| `backend/services/telemetry_ipc_bridge.py` | `adapter` | `<= 250` | Servidor e cliente TCP Loopback (`127.0.0.1:8766`) com despacho `wx.CallAfter` na UI thread e fallback headless em memória |
| `backend/services/telemetry_simulator_keys.py` | `service` | `<= 250` | Handlers de teclas de navegação, seleção em 2 níveis, volume/timing e efeitos ancorados para o simulador programático |
| `backend/services/telemetry_simulator_cmds.py` | `service` | `<= 250` | Handlers de atalhos `Alt+*`, ajustes de volume/timing, seleção `Shift+Setas` e exclusões para o simulador |
| `backend/services/telemetry_simulator.py` | `service` | `<= 250` | Orquestrador de `simulate_steps` (teclas, comandos `/` da paleta, foco e geração de relatórios de simulação) |
| `backend/services/agent_telemetry.py` | `service` | `<= 250` | Fachada compatível `AgentTelemetryService` integrando memória, JSONL Dual-Write, `TelemetrySqliteStore`, `TelemetryIpcBridge` e simulador |
| `backend/services/telemetry_service.py` | `adapter` | `<= 250` | Reexportação compatível de `AgentTelemetryService` e `DiagnosticEvent` |
| `mcp/telemetry_server/__init__.py` | `value` | `<= 250` | Inicializador do pacote do servidor MCP de telemetria |
| `mcp/telemetry_server/sqlite_repository.py` | `adapter` | `<= 250` | Consultas SQLite parametrizadas (`?`) sobre as 5 tabelas, inspeção read-only de projetos `.echo.json` / catálogo SFX e auditoria de `telemetry_mcp_commands` |
| `mcp/telemetry_server/diagnostics_policy.py` | `policy` | `<= 250` | Regras determinísticas puras do Perfil 1 (`DEAD_KEY`, `TTS_TRAMPLE`, `CURSOR_MS_DRIFT`, `ELEVENLABS_WHISPER_LATENCY`, `DPAPI_VAULT_GUARD`) |
| `mcp/telemetry_server/engine_bridge.py` | `adapter` | `<= 250` | Ponte de controle ativo para injeção de teclas/comandos via IPC (`127.0.0.1:8766` / FastAPI `8765` / fallback in-process) e gestão segura de processo |
| `mcp/telemetry_server/mcp_catalog.py` | `value` | `<= 250` | Schemas estáticos das 12 Tools, 5 Resources e 4 Prompts do servidor MCP |
| `mcp/telemetry_server/server.py` | `controller` | `<= 250` | Servidor MCP JSON-RPC 2.0 via `stdio` (com `_ROOT_DIR` no `sys.path`) expondo as 12 Tools, 5 Resources `telemetry://...` e 4 Prompts |

## 2. Esquema Relacional SQLite WAL (`logs/telemetry.db`)

As 5 tabelas obrigatórias e 4 índices validados por `mcp_telemetry_cli.py verify`:
1. `telemetry_sessions` (`session_id`, `cartridge_id`, `pillar_mode`, `process_role`, `started_at_ms`, `ended_at_ms`, `has_bug_marker`, `is_ephemeral`, `is_pinned`)
2. `telemetry_events` (`seq`, `session_id`, `timestamp_ms`, `sim_tick`, `trace_id`, `category`, `source`, `context`, `tts_seq_index`, `wall_clock_iso`, `packet_correlation_id`, `payload`)
3. `telemetry_perf_samples` (`sample_id`, `session_id`, `sim_tick`, `tick_ms`, `max_tick_ms`, `p95_tick_ms`, `ring1_count`, `ring2_count`, `ring3_count`, `ring4_count`, `active_voices`, `periodic_tasks`, `enet_packets_sec`, `slow_queries_count`, `active_reverb`, `ducking_prio`)
4. `telemetry_bug_snapshots` (`marker_id`, `session_id`, `seq_ref`, `note`, `last_tts`, `last_audio`, `cartridge_state_json`, `player_pos_json`)
5. `telemetry_mcp_commands` (`cmd_id`, `session_id`, `trace_id`, `tool_name`, `request_json`, `response_json`, `latency_ms`, `status`)
- Índices: `idx_events_session_trace`, `idx_events_session_cat`, `idx_perf_session_tick`, `idx_bugs_session_seq`.

## 3. Catálogo da Tríade MCP (`mcp/telemetry_server/server.py`)

### 3.1. As 12 Tools
1. `list_sessions`: Lista sessões gravadas em `logs/telemetry.db` com filtros por `has_bug_marker` e limite.
2. `get_trace_timeline`: Reconstrói a linha do tempo causal de um `trace_id` ou dos últimos `N` eventos da sessão.
3. `query_events`: Filtra eventos por `category`, `source`, `context` (`active_panel`) ou substring textual com SQL parametrizado.
4. `audit_accessibility_tts`: Executa a política determinística de acessibilidade NVDA (`DEAD_KEY`, `TTS_TRAMPLE`, foco órfão e verbosidade).
5. `audit_acoustic_packs`: Audita integridade acústica da sessão e do catálogo SFX (`CURSOR_MS_DRIFT`, `DPAPI_VAULT_GUARD`, efeitos ancorados e plugins DSP).
6. `reconstruct_bug_marker`: Reconstrói o contexto completo de um marcador `F12` (`telemetry_bug_snapshots` + 15 eventos anteriores + snapshot do projeto).
7. `get_perf_lod_profile`: Analisa amostras de latência (`telemetry_perf_samples`, `ELEVENLABS_WHISPER_LATENCY` e tempos de resposta de UI).
8. `inspect_cartridge_state`: Inspeciona em modo estritamente read-only o estado atual do projeto ativo (cenas, falas, cursor, seleção e barramentos do mixer).
9. `inspect_save_state`: Inspeciona em modo read-only arquivos `.echo.json` em `projects/`, `data/last_project.json` e a saúde do cofre DPAPI (`data/elevenlabs_config.json`).
10. `inject_input_and_await_trace`: Injeta tecla ou sequência de teclas via `engine_bridge` e retorna o delta de eventos e fala do NVDA do `trace_id`.
11. `execute_olc_command`: Executa um comando natural da Paleta (`/`) ou ação de estúdio via `engine_bridge` com auditoria em `telemetry_mcp_commands`.
12. `manage_engine_process`: Verifica status (`status`, `ping_ipc`, `version`) ou solicita snapshot sob demanda do `EchosphereStudio.exe`.

### 3.2. Os 5 Resources (`telemetry://...`)
1. `telemetry://sessions/latest/summary`: Resumo executivo da sessão mais recente.
2. `telemetry://sessions/latest/anomalies`: Lista de anomalias detectadas e diagnósticos do Perfil 1.
3. `telemetry://sessions/latest/bug_markers`: Todos os marcadores `F12` e snapshots da sessão.
4. `telemetry://studio/project_state`: Estado read-only do roteiro ativo, cenas e cursor.
5. `telemetry://studio/diagnostics_catalog`: Catálogo das regras determinísticas do Perfil 1 (`STUDIO_DAW_ACOUSTIC`).

### 3.3. Os 4 Prompts
1. `investigate_f12_bug`: Roteiro guiado para reconstruir e diagnosticar a causa raiz de um marcador `F12`.
2. `audit_nvda_silent_commands`: Roteiro de verificação de silêncio cirúrgico do NVDA em comandos acústicos (`P`, `Alt+Setas`).
3. `diagnose_timeline_ripple_drift`: Roteiro para auditar deriva de `cursor_ms`, Pre-Roll e ancoragem de SFX.
4. `full_studio_health_check`: Auditoria completa combinando telemetria, cofre DPAPI, latência e estado do projeto.

## 4. Registro Local Restrito ao Projeto (`.agents/plugins/echosphere-telemetry/`)

- O manifesto `.agents/plugins/echosphere-telemetry/plugin.json` e `.agents/plugins/echosphere-telemetry/mcp_config.json` registram o servidor exclusivamente para o workspace `t:\codigos\echosphere-studio`.
- O verificador `tools/governance_rules.py` passa a incluir `mcp` na lista de pastas de produção auditadas (`iter_production_py_files`) e reduz o teto de `backend/services/agent_telemetry.py` para `250` linhas.
