# Role: value
from __future__ import annotations

from typing import Any, Dict, List

TOOLS_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "list_sessions",
        "description": "Lista sessões gravadas em logs/telemetry.db com filtros por presença de marcadores de erro e limite.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20, "description": "Quantidade máxima de sessões a retornar."},
                "only_bugs": {"type": "boolean", "default": False, "description": "Se verdadeiro, filtra apenas sessões que possuem marcadores de erro F12."},
            },
        },
    },
    {
        "name": "get_trace_timeline",
        "description": "Reconstrói a linha do tempo causal de um trace_id ou dos últimos N eventos gravados na sessão.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão (opcional, padrão mais recente)."},
                "trace_id": {"type": "string", "description": "Identificador causal de rastreamento (opcional)."},
                "limit": {"type": "integer", "default": 100, "description": "Quantidade máxima de eventos a recuperar."},
            },
        },
    },
    {
        "name": "query_events",
        "description": "Filtra eventos por categoria, origem, painel contextual ou busca textual na carga útil.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão."},
                "category": {"type": "string", "description": "Categoria exata do evento de diagnóstico."},
                "source": {"type": "string", "description": "Origem do evento (FRONTEND ou BACKEND)."},
                "context": {"type": "string", "description": "Painel ativo de interface no momento do disparo."},
                "text_query": {"type": "string", "description": "Texto a buscar dentro do payload JSON."},
                "limit": {"type": "integer", "default": 100, "description": "Limite de registros retornados."},
            },
        },
    },
    {
        "name": "audit_accessibility_tts",
        "description": "Executa a política determinística de acessibilidade contra teclas mortas, foco órfão e quebra de silêncio do leitor de tela.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão a auditar."},
                "limit": {"type": "integer", "default": 100, "description": "Amostra de eventos recentes para auditoria."},
            },
        },
    },
    {
        "name": "audit_acoustic_packs",
        "description": "Audita integridade acústica da sessão, deriva temporal no cursor e segurança do cofre criptográfico DPAPI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão."},
            },
        },
    },
    {
        "name": "reconstruct_bug_marker",
        "description": "Reconstrói o contexto completo de um marcador F12 com captura do projeto e os 15 eventos imediatamente anteriores.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão."},
                "marker_id": {"type": "integer", "description": "Identificador do marcador específico."},
            },
        },
    },
    {
        "name": "get_perf_lod_profile",
        "description": "Analisa amostras de desempenho de tick, latência de chamadas de voz e tempo de resposta de interface.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Identificador da sessão."},
                "limit": {"type": "integer", "default": 100, "description": "Limite de amostras a inspecionar."},
            },
        },
    },
    {
        "name": "inspect_cartridge_state",
        "description": "Inspeciona em modo somente-leitura o estado do projeto ativo (cenas, falas, cursor e seleção).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "inspect_save_state",
        "description": "Inspeciona projetos e snapshots salvos em data/echosphere.db (SQLite WAL) e a segurança do cofre DPAPI.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "inject_input_and_await_trace",
        "description": "Injeta tecla ou sequência de teclas na aplicação e aguarda o delta causal com eventos e fala do leitor de tela.",
        "inputSchema": {
            "type": "object",
            "required": ["key"],
            "properties": {
                "key": {"type": "string", "description": "Combinação de teclas a injetar (ex: space, arrowdown, p)."},
                "panel": {"type": "string", "default": "SCRIPT", "description": "Painel de destino da tecla."},
                "trace_id": {"type": "string", "description": "Identificador de rastro opcional."},
            },
        },
    },
    {
        "name": "execute_olc_command",
        "description": "Executa um comando natural da paleta de ações ou estúdio via ponte ativa com registro em auditoria.",
        "inputSchema": {
            "type": "object",
            "required": ["command_text"],
            "properties": {
                "command_text": {"type": "string", "description": "Texto do comando da paleta (ex: /ajuda, /exportar)."},
                "trace_id": {"type": "string", "description": "Identificador de rastro opcional."},
            },
        },
    },
    {
        "name": "manage_engine_process",
        "description": "Verifica a integridade do processo principal do estúdio, conectividade por soquete local e versão do sistema.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "default": "status", "description": "Operação de inspeção de processo."},
            },
        },
    },
]

RESOURCES_DEFINITIONS: List[Dict[str, Any]] = [
    {"uri": "telemetry://sessions/latest/summary", "name": "Resumo da Última Sessão", "mimeType": "application/json"},
    {"uri": "telemetry://sessions/latest/anomalies", "name": "Anomalias da Última Sessão", "mimeType": "application/json"},
    {"uri": "telemetry://sessions/latest/bug_markers", "name": "Marcadores de Bug da Última Sessão", "mimeType": "application/json"},
    {"uri": "telemetry://studio/project_state", "name": "Estado do Projeto no Estúdio", "mimeType": "application/json"},
    {"uri": "telemetry://studio/diagnostics_catalog", "name": "Catálogo de Regras de Diagnóstico", "mimeType": "application/json"},
]

PROMPTS_DEFINITIONS: List[Dict[str, Any]] = [
    {"name": "investigate_f12_bug", "description": "Roteiro guiado para reconstruir e diagnosticar a causa raiz de um marcador F12."},
    {"name": "audit_nvda_silent_commands", "description": "Roteiro de verificação de silêncio cirúrgico do leitor de tela em comandos acústicos."},
    {"name": "diagnose_timeline_ripple_drift", "description": "Roteiro para auditar deriva de cursor temporal e alinhamento de efeitos sonoros."},
    {"name": "full_studio_health_check", "description": "Auditoria completa combinando telemetria, integridade do cofre, latência e projeto."},
]
