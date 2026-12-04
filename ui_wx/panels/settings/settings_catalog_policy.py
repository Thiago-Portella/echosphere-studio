# Role: policy
"""Políticas puras de construção de catálogo, rótulos de tema e autosave das Configurações."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

THEME_CYCLE: List[str] = ["system", "dark", "light"]
THEME_LABELS: Dict[str, str] = {
    "system": "Automático (Seguir o Windows)",
    "dark": "Escuro de Alto Contraste (Dark Studio)",
    "light": "Claro de Alto Contraste (Light Paper)",
}

AUTOSAVE_MODES: List[Dict[str, Any]] = [
    {"id": "CONTINUOUS", "label": "Contínuo a cada alteração (0s)", "interval": 0, "enabled": True},
    {"id": "15S", "label": "A cada 15 segundos", "interval": 15, "enabled": True},
    {"id": "30S", "label": "A cada 30 segundos", "interval": 30, "enabled": True},
    {"id": "60S", "label": "A cada 60 segundos", "interval": 60, "enabled": True},
    {"id": "120S", "label": "A cada 120 segundos", "interval": 120, "enabled": True},
    {"id": "OFF", "label": "Desativado (Apenas Manual com Ctrl+S)", "interval": 0, "enabled": False},
]


def format_autosave_label(auto_save_enabled: bool, auto_save_interval_sec: int) -> str:
    """Formata o rótulo legível da política atual de salvamento automático."""
    if not auto_save_enabled:
        return "Desativado (Apenas Manual com Ctrl+S)"
    if auto_save_interval_sec <= 0:
        return "Contínuo a cada alteração (0s)"
    return f"A cada {auto_save_interval_sec} segundos"


def find_autosave_mode_index(auto_save_enabled: bool, auto_save_interval_sec: int) -> int:
    """Retorna o índice correspondente em `AUTOSAVE_MODES` para a configuração atual."""
    if not auto_save_enabled:
        return len(AUTOSAVE_MODES) - 1
    interval = max(0, int(auto_save_interval_sec))
    for idx, mode in enumerate(AUTOSAVE_MODES):
        if mode["enabled"] and int(mode["interval"]) == interval:
            return idx
    return 0


def build_audio_device_names(audio_devices: List[Dict[str, Any]]) -> List[str]:
    """Constrói a lista padronizada de nomes de dispositivos de saída iniciando pelo padrão do sistema."""
    return ["Padrão do Sistema Windows"] + [
        str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(audio_devices)
    ]


def build_settings_items_model(
    *,
    agent_diagnostic_enabled: bool,
    smart_ducking_announcements: bool,
    earcons_enabled: bool,
    split_monitoring_enabled: bool,
    elevenlabs_api_key_configured: bool,
    elevenlabs_quality_mode: str,
    continuous_preroll_ms: int,
    auto_save_enabled: bool,
    auto_save_interval_sec: int,
    audio_devices: List[Dict[str, Any]],
    main_device_idx: int,
    monitor_device_idx: int,
    eleven_status: Dict[str, Any],
    theme_id: str,
    backups: List[Dict[str, Any]],
    selected_backup_idx: int,
) -> Tuple[List[Dict[str, str]], int]:
    """Constrói puramente os 15 itens do painel Configurações e retorna `(itens, backup_idx_ajustado)`."""
    dev_names = build_audio_device_names(audio_devices)
    out_label = dev_names[main_device_idx % len(dev_names)]
    mon_label = dev_names[monitor_device_idx % len(dev_names)]

    sub = eleven_status.get("subscription") or {}
    key_configured = bool(eleven_status.get("api_key_configured") or elevenlabs_api_key_configured)
    raw_masked: Optional[str] = eleven_status.get("masked_key") or eleven_status.get("masked_api_key")
    if key_configured and raw_masked and raw_masked != "NÃO_CONFIGURADA":
        masked_key = f"Configurada ({raw_masked})"
    elif key_configured:
        masked_key = "Configurada"
    else:
        masked_key = "Não configurada (Modo Offline)"

    char_used = sub.get("character_count", eleven_status.get("character_count", 0))
    char_limit = sub.get("character_limit", eleven_status.get("character_limit", 10000))
    rem_credits = sub.get("remaining_credits", max(0, int(char_limit) - int(char_used)))
    tier_str = sub.get("tier") or eleven_status.get("tier") or "free"
    quota_str = f"{rem_credits} disponíveis de {char_limit} créditos ({char_used} usados — {tier_str})"

    q_label = (
        "Modo Estúdio Dramático Eleven v4 (1x crédito)"
        if elevenlabs_quality_mode == "STUDIO_V3"
        else "Modo Rascunho Eleven v4 Turbo (0.5x crédito)"
    )

    clamped_backup_idx = selected_backup_idx
    if backups:
        clamped_backup_idx = max(0, min(len(backups) - 1, selected_backup_idx))
        bk = backups[clamped_backup_idx]
        bk_name = bk.get("backup_id") or bk.get("filename") or "backup"
        bk_label = f"{bk_name} ({clamped_backup_idx + 1} de {len(backups)})"
    else:
        bk_label = "Nenhum ponto de restauração disponível ainda"

    items = [
        {
            "id": "DEBUG_MODE",
            "title": "1. Modo Debug & Caixa-Preta (Agent Flight Recorder)",
            "value": "ATIVADO (logs/telemetry.db)" if agent_diagnostic_enabled else "DESATIVADO",
            "hint": "Enter/Espaço alterna | Ctrl+Shift+D em qualquer painel",
        },
        {
            "id": "SMART_DUCKING",
            "title": "2. Smart Ducking nas Falas do NVDA",
            "value": "ATIVADO (Enxuto durante reprodução)" if smart_ducking_announcements else "DESATIVADO",
            "hint": "Enter/Espaço ativa ou desativa",
        },
        {
            "id": "EARCONS",
            "title": "3. Bipes Acústicos de Feedback (Earcons)",
            "value": "ATIVADOS" if earcons_enabled else "DESATIVADOS",
            "hint": "Enter/Espaço ativa ou desativa bipes de confirmação",
        },
        {
            "id": "SPLIT_MONITORING",
            "title": "4. Split-Monitoring (Separar NVDA e Mixagem)",
            "value": "ATIVADO" if split_monitoring_enabled else "DESATIVADO",
            "hint": "Enter/Espaço ativa ou desativa roteamento duplo",
        },
        {
            "id": "OUTPUT_DEVICE",
            "title": "5. Placa de Som Principal (Saída da Mixagem)",
            "value": out_label,
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
        },
        {
            "id": "MONITOR_DEVICE",
            "title": "6. Saída Secundária de Monitoração / Cues",
            "value": mon_label,
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
        },
        {
            "id": "ELEVEN_API_KEY",
            "title": "7. Chave de API ElevenLabs (ELEVENLABS_API_KEY)",
            "value": masked_key,
            "hint": "Enter abre caixa segura para colar/atualizar sua chave",
        },
        {
            "id": "ELEVEN_QUALITY",
            "title": "8. Motor de Qualidade e Custo ElevenLabs",
            "value": q_label,
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
        },
        {
            "id": "ELEVEN_QUOTA",
            "title": "9. Saldo de Créditos e Economia de Cache SHA-256",
            "value": quota_str,
            "hint": "Enter consulta saldo atualizado a custo zero",
        },
        {
            "id": "VISUAL_THEME",
            "title": "10. Tema Visual de Alto Contraste",
            "value": THEME_LABELS.get(theme_id, theme_id),
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
        },
        {
            "id": "AUTOSAVE_MODE",
            "title": "11. Modo de Salvamento Automático Silencioso",
            "value": format_autosave_label(auto_save_enabled, auto_save_interval_sec),
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
        },
        {
            "id": "BACKUP_CYCLE",
            "title": "12. Ponto de Restauração Automático (Backup)",
            "value": bk_label,
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla backups | Ctrl+Enter abre lista",
        },
        {
            "id": "BACKUP_RESTORE",
            "title": "13. Restaurar Ponto de Restauração Selecionado",
            "value": "Reverte o projeto para o backup escolhido no item 12 (suporta Ctrl+Z)",
            "hint": "Enter restaura imediatamente",
        },
        {
            "id": "FLAG_BUG",
            "title": "14. Marcar Bug / Anomalia Acústica na Caixa-Preta (F12)",
            "value": "Grava marcador USER_BUG_MARKER instantâneo no log",
            "hint": "Enter ou F12 registra anomalia para auditoria",
        },
        {
            "id": "CONTINUOUS_PREROLL",
            "title": "15. Pré-Roll na Reprodução Contínua (Ctrl+Espaço)",
            "value": f"{int(continuous_preroll_ms or 0)} ms",
            "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla (0 a 5000 ms) | Ctrl+Enter lista",
        },
    ]
    return items, clamped_backup_idx
