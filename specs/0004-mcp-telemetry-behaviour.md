# Spec 0004 (Behaviour): Cenários Observáveis do Servidor MCP de Telemetria e Controle do Echosphere Studio

- **Status:** Accepted
- **Data:** 2026-11-10

## 1. Exemplo Concreto de Uso (Aprovado pelo Humano)

```powershell
# 1. Verificação completa de governança, testes e integridade do servidor MCP
C:\Python314\python.exe tools/dev.py check
C:\Python314\python.exe "C:\Users\usuario\.gemini\config\plugins\mcp-telemetry-architect\scripts\mcp_telemetry_cli.py" verify "t:\codigos\echosphere-studio"

# 2. Protocolo JSON-RPC stdio do Servidor MCP (12 Tools, 5 Resources, 4 Prompts)
# Tool: reconstruct_bug_marker / audit_accessibility_tts / inject_input_and_await_trace
```

## 2. Cenários Observáveis (Given / When / Then)

### Cenário 1: Gravação Dual-Write (SQLite WAL + JSONL) com Sanitização de Credenciais
- **Dado (Given):** O `AgentTelemetryService` ativo no `EchosphereStudio` com banco `logs/telemetry.db` em modo `WAL`.
- **Quando (When):** Um evento `KEY_PRESS`, `SCREEN_READER_OUTPUT`, `USER_BUG_MARKER` (`F12`) ou evento contendo chave `sk_...` / `xi-...` é registrado via `record_event` ou `flag_user_bug`.
- **Então (Then):**
  1. O evento é persistido em `telemetry_events` (e `telemetry_bug_snapshots` quando `USER_BUG_MARKER`) com `trace_id`, `tts_seq_index` incremental e `wall_clock_iso` ISO-8601;
  2. Qualquer credencial sensível (`sk_`, `sk-`, `xi-`, `AIza`, tokens) é mascarada antes de tocar o SQLite ou o arquivo `logs/latest_session.jsonl`;
  3. Se `category == "USER_BUG_MARKER"`, `telemetry_sessions.has_bug_marker` passa para `1`, blindando a sessão contra expurgo na rotação das últimas 100 sessões.

### Cenário 2: Diagnóstico Determinístico do Perfil 1 (`STUDIO_DAW_ACOUSTIC`)
- **Dado (Given):** Eventos gravados em uma sessão no banco `logs/telemetry.db`.
- **Quando (When):** As ferramentas `audit_accessibility_tts`, `audit_acoustic_packs` ou `get_perf_lod_profile` são invocadas no servidor MCP.
- **Então (Then):** `diagnostics_policy.py` avalia deterministicamente:
  1. `DEAD_KEY`: tecla sem resposta (`unhandled=True`, latência `> 100ms` ou foco órfão `document.body`/`null`);
  2. `TTS_TRAMPLE`: fala indevida do NVDA durante comandos de escuta crítica (`key_combo == "P"` no micro-loop zero-crossing ou ajuste de volume in-place dentro dos limites `-60 dB .. +24 dB`);
  3. `CURSOR_MS_DRIFT`: dessincronia ou deriva de `cursor_ms` após alinhamento forçado ou corte com Ripple;
  4. `ELEVENLABS_WHISPER_LATENCY`: chamadas de síntese/alinhamento lentas ou `sync_from_project >= 25ms`;
  5. `DPAPI_VAULT_GUARD`: verificação de que `data/elevenlabs_config.json` não contém `api_key` em texto aberto.

### Cenário 3: Controle Bidirecional Thread-Safe (`inject_input_and_await_trace` e `execute_studio_command`)
- **Dado (Given):** A ponte IPC ativa em `telemetry_ipc_bridge.py` (`127.0.0.1:8766` ou fallback headless em memória).
- **Quando (When):** O agente chama `inject_input_and_await_trace` (ex.: tecla `ArrowDown` ou `P`) ou `execute_studio_command` (ex.: `/pausa +200ms`).
- **Então (Then):** A ação é executada de forma thread-safe (`wx.CallAfter` quando a janela `wx.App` está ativa, ou simulador/parser em memória quando headless), a execução é auditada na tabela `telemetry_mcp_commands` e o servidor retorna o envelope padronizado `{ok, session_id, trace_id, summary, data, diagnostics, suggested_actions}` com o texto falado pelo NVDA, `cursor_ms` e `active_panel`.

### Cenário 4: Escopo Estritamente Local do Plugin no Projeto (`t:\codigos\echosphere-studio`)
- **Dado (Given):** O pacote do plugin registrado em `.agents/plugins/echosphere-telemetry/plugin.json` e `.agents/plugins/echosphere-telemetry/mcp_config.json`.
- **Quando (When):** O Antigravity descobre customizações no workspace `t:\codigos\echosphere-studio`.
- **Então (Then):** O servidor MCP `echosphere-telemetry` fica disponível apenas neste projeto, e não existe nenhuma pasta `echosphere-telemetry` dentro do diretório global `~/.gemini/config/plugins/`.
