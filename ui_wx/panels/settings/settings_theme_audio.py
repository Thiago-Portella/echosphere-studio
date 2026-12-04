# Role: controller
"""Construção de UI, tema visual, sincronização de dispositivos e status ElevenLabs."""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any, Optional

import wx

import backend.main as bm
from ui_wx.focus_guard import is_window_alive
from ui_wx.panels.settings.settings_catalog_policy import build_audio_device_names

_LOGGER = logging.getLogger(__name__)


def _facade_symbol(name: str, default: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.settings_panel")
    return getattr(facade, name, default) if facade is not None else default


def build_settings_ui(panel: Any) -> None:
    """Constrói os controles nativos Win32 do painel de Configurações."""
    wx_mod = _facade_symbol("wx", wx)
    root_sizer = wx_mod.BoxSizer(wx_mod.VERTICAL)

    lbl_head = wx_mod.StaticText(
        panel,
        label=(
            "Configurações & Diagnóstico (Setas Cima/Baixo navegam | "
            "Enter/Espaço ou Esquerda/Direita altera ou cicla | "
            "Shift+Enter retrocede | Ctrl+Enter abre lista pesquisável)"
        ),
    )
    root_sizer.Add(lbl_head, 0, wx_mod.ALL | wx_mod.EXPAND, 6)

    panel.list_ctrl = wx_mod.ListCtrl(
        panel,
        style=wx_mod.LC_REPORT | wx_mod.LC_SINGLE_SEL | wx_mod.BORDER_SUNKEN | wx_mod.WANTS_CHARS,
    )
    panel.list_ctrl.SetName("Lista de Configurações do Echosphere Studio")
    panel.list_ctrl.InsertColumn(0, "Opção de Configuração", width=340)
    panel.list_ctrl.InsertColumn(1, "Valor Atual", width=380)
    panel.list_ctrl.InsertColumn(2, "Instrução / Atalho", width=420)
    root_sizer.Add(panel.list_ctrl, 1, wx_mod.EXPAND | wx_mod.LEFT | wx_mod.RIGHT | wx_mod.BOTTOM, 6)

    btn_bar = wx_mod.BoxSizer(wx_mod.HORIZONTAL)
    panel.btn_activate = wx_mod.Button(panel, label="&Alterar / Executar Selecionado (Enter)")
    panel.btn_dropdown = wx_mod.Button(panel, label="Abrir &Menu de Opções (Ctrl+Enter)")
    panel.btn_bug = wx_mod.Button(panel, label="Marcar &Bug na Caixa-Preta (F12)")
    btn_bar.Add(panel.btn_activate, 0, wx_mod.RIGHT, 6)
    btn_bar.Add(panel.btn_dropdown, 0, wx_mod.RIGHT, 6)
    btn_bar.Add(panel.btn_bug, 0)
    root_sizer.Add(btn_bar, 0, wx_mod.LEFT | wx_mod.RIGHT | wx_mod.BOTTOM, 6)

    panel.SetSizer(root_sizer)
    panel.list_ctrl.Bind(wx_mod.EVT_LIST_ITEM_SELECTED, panel._on_item_selected)
    panel.list_ctrl.Bind(wx_mod.EVT_KEY_DOWN, panel._on_key_down)
    panel.list_ctrl.Bind(wx_mod.EVT_CHAR, lambda e: e.Skip() if e.GetKeyCode() == wx_mod.WXK_TAB else None)
    panel.list_ctrl.Bind(wx_mod.EVT_CONTEXT_MENU, panel._on_context_menu)
    panel.list_ctrl.Bind(wx_mod.EVT_SET_FOCUS, panel._on_list_focus)

    panel.btn_activate.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.activate_selected(direction=1))
    panel.btn_dropdown.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.open_dropdown_for_selected())
    panel.btn_bug.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.controller.flag_user_bug("Bug reportado no painel Configurações"))


def sync_device_indices_from_settings(panel: Any) -> None:
    s = panel.controller.project.settings
    dev_names = build_audio_device_names(panel.audio_devices)
    main_saved = (getattr(s, "main_output_device", "") or "").strip()
    mon_saved = (getattr(s, "monitor_output_device", "") or "").strip()

    def _match_idx(saved_name: str, fallback_idx: int) -> int:
        if not saved_name or saved_name.lower().startswith("padrão do sistema"):
            return 0
        s_low = saved_name.lower()
        for idx, nm in enumerate(dev_names):
            if nm.lower() == s_low or (len(s_low) >= 12 and s_low in nm.lower()):
                return idx
        return fallback_idx if 0 <= fallback_idx < len(dev_names) else 0

    panel.main_device_idx = _match_idx(main_saved, panel.main_device_idx)
    panel.monitor_device_idx = _match_idx(mon_saved, panel.monitor_device_idx)


def refresh_elevenlabs_bg_if_needed(panel: Any) -> None:
    bm_mod = _facade_symbol("bm", bm)
    wx_mod = _facade_symbol("wx", wx)
    if panel._fetching_eleven_bg or not bm_mod.state.elevenlabs.has_api_key():
        return
    if getattr(bm_mod.state.elevenlabs, "_cached_subscription_info", None) is not None:
        return
    panel._fetching_eleven_bg = True

    def _safe_call_after(fn: Any) -> None:
        get_app = getattr(wx_mod, "GetApp", None)
        if callable(get_app) and get_app() is None:
            return
        try:
            wx_mod.CallAfter(fn)
        except (AssertionError, RuntimeError) as call_exc:
            _LOGGER.debug("wx.App indisponível ao agendar callback em background: %s", call_exc)

    def _worker() -> None:
        try:
            live_st = bm_mod.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=True)

            def _apply() -> None:
                if not is_window_alive(panel):
                    return
                panel._fetching_eleven_bg = False
                panel.eleven_status = live_st
                panel._populate_rows()

            _safe_call_after(_apply)
        except Exception as exc:
            _LOGGER.debug("Erro ao consultar ElevenLabs em background: %s", exc)

            def _reset_flag() -> None:
                if is_window_alive(panel):
                    panel._fetching_eleven_bg = False

            _safe_call_after(_reset_flag)

    threading.Thread(target=_worker, daemon=True).start()


def sync_settings_from_project(panel: Any) -> None:
    bm_mod = _facade_symbol("bm", bm)
    try:
        dev_resp = bm_mod.get_audio_devices()
        panel.audio_devices = dev_resp.get("output_devices", []) or dev_resp.get("devices", []) or []
    except Exception as exc:
        _LOGGER.debug("Erro ao listar dispositivos de áudio: %s", exc)
        panel.audio_devices = []

    panel._sync_device_indices_from_settings()

    try:
        panel.eleven_status = bm_mod.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=False)
    except Exception as exc:
        _LOGGER.debug("Erro ao ler status ElevenLabs em cache: %s", exc)
        panel.eleven_status = {}

    panel._refresh_elevenlabs_bg_if_needed()

    try:
        b_resp = bm_mod.api_list_project_backups(active_panel="SETTINGS")
        panel.backups = b_resp.get("backups", []) or []
    except Exception as exc:
        _LOGGER.debug("Erro ao listar backups do projeto: %s", exc)
        panel.backups = []

    panel._populate_rows()


def apply_audio_device_selection(panel: Any, is_monitor: bool, idx: int) -> None:
    bm_mod = _facade_symbol("bm", bm)
    dev_names = build_audio_device_names(panel.audio_devices)
    clean_idx = idx % len(dev_names)
    chosen_label = dev_names[clean_idx]
    dev_id: Optional[int] = None
    if clean_idx > 0 and (clean_idx - 1) < len(panel.audio_devices):
        dev_id = int(panel.audio_devices[clean_idx - 1].get("id", 0))

    current_enabled = bool(getattr(getattr(panel.controller, "project", None), "settings", None) and getattr(panel.controller.project.settings, "split_monitoring_enabled", False))
    if is_monitor:
        panel.monitor_device_idx = clean_idx
        resp = bm_mod.configure_split_monitoring(
            bm_mod.SplitMonitoringRequest(
                enabled=current_enabled,
                monitor_device_id=dev_id,
                monitor_device_name=chosen_label,
                reset_monitor_default=(clean_idx == 0),
            )
        )
    else:
        panel.main_device_idx = clean_idx
        resp = bm_mod.configure_split_monitoring(
            bm_mod.SplitMonitoringRequest(
                enabled=current_enabled,
                main_device_id=dev_id,
                main_device_name=chosen_label,
                reset_main_default=(clean_idx == 0),
            )
        )
    panel._populate_rows()
    panel.controller.announce(
        resp.get("spoken")
        or (f"Saída de monitoração: {chosen_label}" if is_monitor else f"Placa de som principal: {chosen_label}")
    )


def apply_visual_theme(panel: Any, theme_id: str) -> None:
    wx_mod = _facade_symbol("wx", wx)
    top = panel.GetTopLevelParent()
    if not top:
        return
    if theme_id == "dark":
        bg, fg, list_bg = wx_mod.Colour(24, 26, 31), wx_mod.Colour(240, 244, 248), wx_mod.Colour(18, 20, 24)
    elif theme_id == "light":
        bg, fg, list_bg = wx_mod.Colour(255, 255, 255), wx_mod.Colour(17, 17, 17), wx_mod.Colour(250, 250, 250)
    else:
        bg = wx_mod.SystemSettings.GetColour(wx_mod.SYS_COLOUR_BTNFACE)
        fg = wx_mod.SystemSettings.GetColour(wx_mod.SYS_COLOUR_BTNTEXT)
        list_bg = wx_mod.SystemSettings.GetColour(wx_mod.SYS_COLOUR_WINDOW)

    def _apply_recursive(win: wx.Window) -> None:
        if not win:
            return
        try:
            target_bg = list_bg if isinstance(win, (wx_mod.ListCtrl, wx_mod.ListBox, wx_mod.TextCtrl, wx_mod.Choice)) else bg
            win.SetBackgroundColour(target_bg)
            win.SetForegroundColour(fg)
        except Exception as exc:
            _LOGGER.debug("Erro ao aplicar tema em controle filho: %s", exc)
        for child in win.GetChildren():
            _apply_recursive(child)

    try:
        top.SetBackgroundColour(bg)
        top.SetForegroundColour(fg)
        for p_attr in ("script_panel", "mixer_panel", "vst_panel", "settings_panel"):
            pnl = getattr(top, p_attr, None)
            if pnl is not None:
                pnl.SetBackgroundColour(bg)
                pnl.SetForegroundColour(fg)
                _apply_recursive(pnl)
                pnl.Refresh()
        top.Refresh()
    except Exception as exc:
        _LOGGER.debug("Erro ao aplicar tema visual na janela principal: %s", exc)
