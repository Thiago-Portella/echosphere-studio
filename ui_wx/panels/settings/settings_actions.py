# Role: controller
"""Ações de ativação, navegação por teclado e menu de contexto das Configurações."""

from __future__ import annotations

import sys
from typing import Any

import wx

import backend.main as bm
from ui_wx.focus_guard import is_auto_repeat
from ui_wx.panels.settings.settings_catalog_policy import THEME_CYCLE, THEME_LABELS


def _facade_symbol(name: str, default: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.settings_panel")
    return getattr(facade, name, default) if facade is not None else default


def _push_undo_if_supported(controller: Any, label: str) -> None:
    st = getattr(controller, "state", None)
    if st is not None and hasattr(st, "push_undo"):
        st.push_undo(label)


def activate_selected_setting(panel: Any, direction: int = 1) -> None:
    """Executa ou cicla a opção de configuração selecionada."""
    items = panel._build_items_model()
    if not (0 <= panel.selected_idx < len(items)):
        return
    item_id = items[panel.selected_idx]["id"]
    s = panel.controller.project.settings
    bm_mod = _facade_symbol("bm", bm)

    if item_id == "DEBUG_MODE":
        panel.controller.toggle_telemetry()
        panel._populate_rows()
    elif item_id == "SMART_DUCKING":
        _push_undo_if_supported(panel.controller, "Alternar Smart Ducking")
        s.smart_ducking_announcements = not s.smart_ducking_announcements
        panel.controller.sync_autosave_state()
        panel._populate_rows()
        panel.controller.announce(f"Smart Ducking {'ATIVADO' if s.smart_ducking_announcements else 'DESATIVADO'}.")
    elif item_id == "EARCONS":
        _push_undo_if_supported(panel.controller, "Alternar Bipes Acústicos")
        s.earcons_enabled = not s.earcons_enabled
        panel.controller.sync_autosave_state()
        panel._populate_rows()
        panel.controller.announce(f"Bipes Acústicos {'ATIVADOS' if s.earcons_enabled else 'DESATIVADOS'}.")
    elif item_id == "SPLIT_MONITORING":
        resp = bm_mod.configure_split_monitoring(bm_mod.SplitMonitoringRequest(enabled=not s.split_monitoring_enabled))
        panel._populate_rows()
        panel.controller.announce(resp.get("spoken") or "Split-Monitoring atualizado.")
    elif item_id in ("OUTPUT_DEVICE", "MONITOR_DEVICE"):
        is_mon = item_id == "MONITOR_DEVICE"
        total = 1 + len(panel.audio_devices)
        cur = panel.monitor_device_idx if is_mon else panel.main_device_idx
        panel._apply_audio_device_selection(is_monitor=is_mon, idx=(cur + direction) % total)
    elif item_id == "ELEVEN_API_KEY":
        panel._prompt_api_key()
    elif item_id == "ELEVEN_QUALITY":
        resp = bm_mod.update_elevenlabs_config(bm_mod.ElevenLabsConfigRequest(direction=direction, active_panel="SETTINGS"))
        panel._populate_rows()
        panel.controller.announce(resp.get("spoken") or "Modo de qualidade alterado.")
    elif item_id == "ELEVEN_QUOTA":
        panel.eleven_status = bm_mod.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=True)
        panel._populate_rows()
        panel.controller.announce(panel.eleven_status.get("spoken") or "Status ElevenLabs atualizado.")
    elif item_id == "VISUAL_THEME":
        cur = panel.controller.read_draft("color-scheme") or "system"
        cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
        nxt = THEME_CYCLE[(cur_idx + direction) % len(THEME_CYCLE)]
        panel.controller.write_draft("color-scheme", nxt)
        panel.apply_visual_theme(nxt)
        panel._populate_rows()
        panel.controller.announce(f"Tema visual alterado para: {THEME_LABELS[nxt]}.")
    elif item_id == "AUTOSAVE_MODE":
        resp = bm_mod.api_update_autosave_config(bm_mod.AutoSaveConfigRequest(direction=direction, active_panel="SETTINGS"))
        panel._populate_rows()
        panel.controller.announce(resp.get("spoken") or f"Salvamento automático: {panel._get_autosave_label()}")
    elif item_id == "BACKUP_CYCLE":
        if not panel.backups:
            panel.controller.announce("Nenhum ponto de restauração disponível.")
            return
        panel.selected_backup_idx = (panel.selected_backup_idx + direction) % len(panel.backups)
        panel._populate_rows()
        bk = panel.backups[panel.selected_backup_idx]
        bk_name = bk.get("backup_id") or bk.get("filename") or "backup"
        panel.controller.announce(f"Ponto de restauração selecionado ({panel.selected_backup_idx + 1} de {len(panel.backups)}): {bk_name}")
    elif item_id == "BACKUP_RESTORE":
        if not panel.backups:
            panel.controller.announce("Nenhum ponto de restauração disponível para restaurar.")
            return
        bk = panel.backups[panel.selected_backup_idx]
        bk_id = bk.get("backup_id") or bk.get("filename") or "latest"
        resp = bm_mod.api_restore_project_backup(bm_mod.BackupRestoreRequest(backup_id=str(bk_id), active_panel="SETTINGS"))
        panel.sync_from_project()
        panel.controller.announce(resp.get("spoken") or "Backup restaurado.")
    elif item_id == "FLAG_BUG":
        panel.controller.flag_user_bug("Marcador acionado nas Configurações")
    elif item_id == "CONTINUOUS_PREROLL":
        opts = (0, 1000, 2000, 3000, 5000)
        cur = int(getattr(panel.controller.project.settings, "continuous_preroll_ms", 0) or 0)
        cur_i = min(range(len(opts)), key=lambda i: abs(opts[i] - cur))
        nxt = opts[(cur_i + direction) % len(opts)]
        _push_undo_if_supported(panel.controller, "Alterar Pré-roll Contínuo")
        panel.controller.project.settings.continuous_preroll_ms = nxt
        panel.controller.state.auto_save(reason="CONTINUOUS_PREROLL")
        panel._populate_rows()
        panel.controller.announce(f"Pré-roll na reprodução contínua: {nxt} ms ({nxt / 1000.0:.1f} segundos).")


def handle_settings_key_event(
    panel: Any, key_code: int, ctrl: bool = False, alt: bool = False, shift: bool = False, is_repeat: bool = False
) -> bool:
    """Trata atalhos de teclado da lista de Configurações preservando chamadas pela instância."""
    wx_mod = _facade_symbol("wx", wx)
    if is_repeat and key_code not in (wx_mod.WXK_UP, wx_mod.WXK_DOWN, wx_mod.WXK_PAGEUP, wx_mod.WXK_PAGEDOWN):
        return True
    items = panel._build_items_model()
    total = len(items)
    if total == 0:
        return False

    if key_code == wx_mod.WXK_ESCAPE and not ctrl and not alt:
        frame = panel.GetTopLevelParent()
        if hasattr(frame, "switch_to_panel"):
            frame.switch_to_panel("SCRIPT", announce=False)
            panel.controller.announce("De volta ao Roteiro Vivo.")
        return True

    nav_targets = {
        wx_mod.WXK_DOWN: min(total - 1, panel.selected_idx + 1),
        wx_mod.WXK_UP: max(0, panel.selected_idx - 1),
        wx_mod.WXK_HOME: 0,
        wx_mod.WXK_END: total - 1,
        wx_mod.WXK_PAGEDOWN: min(total - 1, panel.selected_idx + 5),
        wx_mod.WXK_PAGEUP: max(0, panel.selected_idx - 5),
    }
    if key_code in nav_targets and not ctrl and not alt:
        panel.select_row(nav_targets[key_code], announce=True)
        return True

    if key_code in (wx_mod.WXK_RETURN, wx_mod.WXK_NUMPAD_ENTER, wx_mod.WXK_SPACE) and not alt:
        panel.open_dropdown_for_selected() if ctrl else panel.activate_selected(direction=-1 if shift else 1)
        return True

    if key_code in (wx_mod.WXK_LEFT, wx_mod.WXK_RIGHT) and not ctrl and not alt and 0 <= panel.selected_idx < total:
        if items[panel.selected_idx]["id"] in (
            "DEBUG_MODE", "SMART_DUCKING", "EARCONS", "SPLIT_MONITORING",
            "OUTPUT_DEVICE", "MONITOR_DEVICE", "ELEVEN_QUALITY", "VISUAL_THEME",
            "AUTOSAVE_MODE", "BACKUP_CYCLE", "CONTINUOUS_PREROLL",
        ):
            panel.activate_selected(direction=-1 if key_code == wx_mod.WXK_LEFT else 1)
            return True

    if key_code == ord("H") and not ctrl and not alt and not shift:
        panel.announce_current_item()
        return True

    return False


def show_settings_context_menu(panel: Any) -> None:
    """Exibe menu de contexto acessível para a opção selecionada nas Configurações."""
    wx_mod = _facade_symbol("wx", wx)
    menu = wx_mod.Menu()
    id_act, id_prev, id_drop, id_bug = wx_mod.NewIdRef(), wx_mod.NewIdRef(), wx_mod.NewIdRef(), wx_mod.NewIdRef()
    menu.Append(id_act, "Executar / Avançar Opção\tEnter")
    menu.Append(id_prev, "Retroceder Opção\tShift+Enter")
    menu.Append(id_drop, "Abrir Menu Pesquisável da Opção...\tCtrl+Enter")
    menu.AppendSeparator()
    menu.Append(id_bug, "Marcar Bug na Caixa-Preta\tF12")
    panel.Bind(wx_mod.EVT_MENU, lambda _e: panel.activate_selected(1), id=id_act)
    panel.Bind(wx_mod.EVT_MENU, lambda _e: panel.activate_selected(-1), id=id_prev)
    panel.Bind(wx_mod.EVT_MENU, lambda _e: panel.open_dropdown_for_selected(), id=id_drop)
    panel.Bind(wx_mod.EVT_MENU, lambda _e: panel.controller.flag_user_bug("Menu de contexto nas Configurações"), id=id_bug)
    panel.PopupMenu(menu)
    menu.Destroy()


def auto_repeat_flag(event: wx.KeyEvent) -> bool:
    """Resolve `is_auto_repeat` dinamicamente na fachada do painel de Configurações."""
    auto_rep_fn = _facade_symbol("is_auto_repeat", is_auto_repeat)
    return bool(auto_rep_fn(event))
