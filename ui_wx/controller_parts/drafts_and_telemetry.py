# Role: adapter
"""Persistência de rascunhos em KV SQLite, fala NVDA e telemetria na Caixa-Preta."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional, Union

import backend.main as bm
from ui_wx.focus_guard import wx_keycode_to_name

_LOGGER = logging.getLogger(__name__)


def load_drafts_file(controller: Any) -> Dict[str, str]:
    try:
        if controller._drafts_path.exists():
            raw = json.loads(controller._drafts_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k and v is not None:
                        controller.state.project_service.kv_repo.set_draft(str(k), str(v))
            controller._drafts_path.unlink(missing_ok=True)
    except Exception as exc:
        _LOGGER.debug("Erro ao migrar rascunhos legados: %s", exc)
    return controller.state.project_service.kv_repo.load_all_drafts()


def save_drafts_file(controller: Any) -> None:
    if controller._drafts_path.exists():
        controller._drafts_path.unlink(missing_ok=True)


def read_draft(controller: Any, key: str) -> Optional[str]:
    val = controller._drafts.get(key)
    return val if val else None


def write_draft(controller: Any, key: str, value: str) -> None:
    if value and value.strip():
        controller._drafts[key] = value
        controller.state.project_service.kv_repo.set_draft(key, value)
    else:
        controller._drafts.pop(key, None)
        controller.state.project_service.kv_repo.delete_draft(key)
    controller._save_drafts_file()


def clear_draft(controller: Any, key: str) -> None:
    if key in controller._drafts:
        controller._drafts.pop(key, None)
    controller.state.project_service.kv_repo.delete_draft(key)
    controller._save_drafts_file()


def announce(controller: Any, message: str, priority: str = "assertive", assertive: Optional[bool] = None) -> str:
    if assertive is not None:
        priority = "assertive" if assertive else "polite"
    controller._sync_speaker_context()
    return controller.speaker.announce(
        message, priority=priority, active_panel=controller.active_panel, cursor_ms=controller.project.cursor_ms
    )


def silence_announcer(controller: Any) -> None:
    controller.speaker.silence()


def record_telemetry(
    controller: Any,
    category: str,
    summary: str,
    active_element_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    panel: Optional[str] = None,
) -> None:
    if category == "FOCUS_CHANGE" and active_element_id:
        controller.record_focus_change(active_element_id, panel=panel)
        return
    controller.record_client_action(category, summary, details=details, panel=panel)


def record_key_press(
    controller: Any,
    key_name: Union[str, int],
    code: Union[str, int] = "",
    ctrl: bool = False,
    alt: bool = False,
    shift: bool = False,
    is_repeat: bool = False,
) -> None:
    """Registra tecla pressionada ignorando modificadoras isoladas e auto-repeat."""
    if is_repeat:
        return
    resolved_name = wx_keycode_to_name(key_name) if isinstance(key_name, int) else str(key_name)
    resolved_code = wx_keycode_to_name(code) if isinstance(code, int) else (str(code) or resolved_name)
    if (
        not resolved_name
        or resolved_name.startswith(("KeyCode_", "Key_"))
        or resolved_name in ("Control", "Shift", "Alt", "Meta", "WXR_CONTROL", "WXR_SHIFT", "WXR_ALT")
    ):
        return
    mods: List[str] = []
    if ctrl:
        mods.append("Ctrl")
    if alt:
        mods.append("Alt")
    if shift:
        mods.append("Shift")
    combo = f"{'+'.join(mods)}+{resolved_name}" if mods else resolved_name
    now_mono = time.monotonic()
    if combo == controller._last_recorded_key[0] and (now_mono - controller._last_recorded_key[1]) < 0.015:
        return
    controller._last_recorded_key = (combo, now_mono)
    controller.state.telemetry.record_event(
        {
            "category": "KEY_PRESS",
            "source": "FRONTEND",
            "active_panel": controller.active_panel,
            "active_element_id": controller.active_element_id,
            "key_combo": combo,
            "cursor_ms": controller.project.cursor_ms,
            "is_playing": controller.project.is_playing,
            "summary": f"Tecla pressionada: [{combo}] no painel {controller.active_panel}",
            "details": {
                "key": resolved_name,
                "code": resolved_code,
                "combo": combo,
                "is_playing": controller.project.is_playing,
                "active_element_id": controller.active_element_id,
            },
        }
    )


def record_focus_change(controller: Any, element_id: str, panel: Optional[str] = None) -> None:
    if panel is not None:
        controller.active_panel = panel
    controller.active_element_id = element_id
    controller._sync_speaker_context()
    focus_pair = (controller.active_panel, element_id)
    if focus_pair == controller._last_recorded_focus:
        return
    controller._last_recorded_focus = focus_pair
    controller.state.telemetry.record_event(
        {
            "category": "FOCUS_CHANGE",
            "source": "FRONTEND",
            "active_panel": controller.active_panel,
            "active_element_id": element_id,
            "cursor_ms": controller.project.cursor_ms,
            "is_playing": controller.project.is_playing,
            "summary": f"Foco movido para #{element_id} ({controller.active_panel})",
            "details": {"element_id": element_id},
        }
    )


def record_client_action(
    controller: Any,
    category: str,
    summary: str,
    details: Optional[Dict[str, Any]] = None,
    panel: Optional[str] = None,
) -> None:
    controller.state.telemetry.record_event(
        {
            "category": category,
            "source": "FRONTEND",
            "active_panel": panel or controller.active_panel,
            "cursor_ms": controller.project.cursor_ms,
            "summary": summary,
            "details": details or {},
        }
    )


def flag_user_bug(controller: Any, note: str) -> str:
    res = bm.flag_user_bug(bm.BugFlagRequest(note=note, active_panel=controller.active_panel))
    spoken = res.get("spoken") or "Marcador de bug gravado na Caixa-Preta."
    controller.announce(spoken)
    return spoken


def toggle_telemetry(controller: Any, enabled: Optional[bool] = None) -> str:
    target = (not controller.project.settings.agent_diagnostic_enabled) if enabled is None else bool(enabled)
    res = bm.toggle_agent_diagnostic(bm.TelemetryToggleRequest(enabled=target, reason="Alternado pelo usuário"))
    spoken = res.get("spoken") or ("Modo Debug ativado." if target else "Modo Debug desativado.")
    controller.announce(spoken)
    controller._notify_state_change()
    return spoken
