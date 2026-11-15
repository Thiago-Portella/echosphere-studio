# Spec 0004 (Proposal): Servidor MCP Integrado de Telemetria, Diagnóstico Acústico/NVDA e Controle Bidirecional

- **Status:** Accepted
- **Data:** 2026-11-10
- **Perfil:** Perfil 1 — Studio / DAW & Alinhamento Acústico (`STUDIO_DAW_ACOUSTIC`)

## 1. Contexto e Problema

1. O módulo [`backend/services/agent_telemetry.py`](file:///t:/codigos/echosphere-studio/backend/services/agent_telemetry.py) cresceu para **1.198 linhas**, misturando modelos de evento, mascaramento de segredos, persistência em arquivos `.jsonl` soltos (`1.132` arquivos legados em `logs/`), detecção de anomalias e um simulador completo de teclado/comandos.
2. A inspeção manual de arquivos `.jsonl` exige varreduras lineares lentas, não possui correlação indexada sub-5ms por `trace_id` nem integração estruturada via Model Context Protocol (MCP) com ferramentas de diagnóstico acústico, auditoria de silêncio cirúrgico do NVDA e controle bidirecional thread-safe da interface `wxPython`.
3. O usuário solicitou que o plugin MCP resultante fique **habilitado exclusivamente neste projeto** (`t:\codigos\echosphere-studio`), sem poluir o escopo global de outros repositórios.

## 2. Condições de Sucesso (`**Decided**`)

- **Decided:** Importar os `1.132` arquivos `.jsonl` históricos para `logs/telemetry.db` (`1.131` sessões e `125.589` eventos migrados preservando marcadores `F12`), mantendo o espelho Dual-Write em `logs/latest_session.jsonl` e `logs/session_<id>.jsonl` para preservar 100% da paridade com a suíte de testes existente e o executável `EchosphereStudio.exe`.
- **Decided:** Fatiar [`backend/services/agent_telemetry.py`](file:///t:/codigos/echosphere-studio/backend/services/agent_telemetry.py) (`1.198` linhas) em submódulos coesos com **no máximo 250 linhas cada** e cabeçalho obrigatório `# Role:`:
  - `backend/services/telemetry_models.py` (`# Role: value`): `DiagnosticEvent`, funções puras de sanitização de segredos (`mask_api_key_str`, `sanitize_secrets_in_data`) e envelopes de telemetria.
  - `backend/services/telemetry_sqlite_store.py` (`# Role: adapter`): persistência SQLite em modo `WAL` (`PRAGMA foreign_keys=ON`) com as 5 tabelas canônicas, 4 índices sub-5ms e retenção automática das últimas 100 sessões protegendo `has_bug_marker=1` e `is_pinned=1`.
  - `backend/services/telemetry_ipc_bridge.py` (`# Role: adapter`): servidor/cliente TCP Local Loopback (`127.0.0.1:8766`) thread-safe que despacha comandos na UI via `wx.CallAfter` (ou executa em memória no modo headless) e retorna o delta completo do `trace_id`.
  - `backend/services/telemetry_simulator.py` e `backend/services/telemetry_simulator_keys.py` (`# Role: service`): motor de simulação programática de passos extraído do monolito, cada arquivo com `<= 250` linhas.
  - `backend/services/agent_telemetry.py` (`# Role: service`): fachada pública enxuta (`<= 250` linhas) compatível com todos os chamadores atuais (`AppState`, `StudioController`, `main_wx.py` e testes).
- **Decided:** Implementar o servidor MCP em `mcp/telemetry_server/` com 4 módulos `<= 250` linhas cada:
  - `mcp/telemetry_server/sqlite_repository.py` (`# Role: adapter`)
  - `mcp/telemetry_server/diagnostics_policy.py` (`# Role: policy`)
  - `mcp/telemetry_server/engine_bridge.py` (`# Role: adapter`)
  - `mcp/telemetry_server/server.py` (`# Role: controller`) expondo a Tríade Canônica (12 Tools, 5 Resources `telemetry://...` e 4 Prompts) com `_ROOT_DIR` injetado automaticamente em `sys.path`.
- **Decided:** Registrar o plugin **exclusivamente no escopo local do projeto** em `.agents/plugins/echosphere-telemetry/` (`plugin.json` + `mcp_config.json`), garantindo que o servidor MCP fique liberado apenas dentro do workspace `t:\codigos\echosphere-studio` (e não em `~/.gemini/config/plugins/`).

## 3. Alternativas Rejeitadas (`Rejected`)

- **Rejected:** *Instalar o plugin MCP em `~/.gemini/config/plugins/` (escopo global)* — rejeitado porque o usuário exigiu que o plugin fique liberado apenas neste projeto (`t:\codigos\echosphere-studio`), o que no Antigravity é garantido pelo root de descoberta de workspace `.agents/plugins/echosphere-telemetry/`.
- **Rejected:** *Remover a gravação de `logs/latest_session.jsonl`* — rejeitado porque dezenas de testes automatizados e diagnósticos em tempo de execução inspecionam `latest_session.jsonl`; o Dual-Write em SQLite WAL + JSONL mantém compatibilidade total com latência sub-milissegundo.
- **Rejected:** *Manter `backend/services/agent_telemetry.py` com 1.198 linhas na catraca legada* — rejeitado porque a governança do ecossistema exige fatiar o monolito de telemetria em módulos `< 250` linhas e reduzir a catraca em `tools/governance_rules.py` para `250`.
