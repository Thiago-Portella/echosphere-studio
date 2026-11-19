# Role: controller
"""Painel 4 (Alt+5): Configurações, Áudio, ElevenLabs & Modo Debug (SettingsPanel) em wxPython."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional

import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

_LOGGER = logging.getLogger(__name__)

THEME_CYCLE = ["system", "dark", "light"]
THEME_LABELS = {
    "system": "Automático (Seguir o Windows)",
    "dark": "Escuro de Alto Contraste (Dark Studio)",
    "light": "Claro de Alto Contraste (Light Paper)",
}

AUTOSAVE_MODES = [
    {"id": "CONTINUOUS", "label": "Contínuo a cada alteração (0s)", "interval": 0, "enabled": True},
    {"id": "15S", "label": "A cada 15 segundos", "interval": 15, "enabled": True},
    {"id": "30S", "label": "A cada 30 segundos", "interval": 30, "enabled": True},
    {"id": "60S", "label": "A cada 60 segundos", "interval": 60, "enabled": True},
    {"id": "120S", "label": "A cada 120 segundos", "interval": 120, "enabled": True},
    {"id": "OFF", "label": "Desativado (Apenas Manual com Ctrl+S)", "interval": 0, "enabled": False},
]


class SettingsPanel(wx.Panel):
    """Painel de Configurações com lista nativa Win32 de 14 opções e suporte a Ctrl+Enter para Dropdown."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Configurações e Diagnóstico")
        self.controller = controller

        self.selected_idx: int = 0
        self.audio_devices: List[Dict[str, Any]] = []
        self.main_device_idx: int = 0
        self.monitor_device_idx: int = 0
        self.eleven_status: Dict[str, Any] = {}
        self.backups: List[Dict[str, Any]] = []
        self.selected_backup_idx: int = 0
        self._updating_ui = False
        self._fetching_eleven_bg = False

        self._build_ui()
        self.sync_from_project()
        saved_theme = self.controller.read_draft("color-scheme") or "system"
        if saved_theme != "system":
            wx.CallAfter(self.apply_visual_theme, saved_theme)

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_head = wx.StaticText(
            self,
            label="Configurações & Diagnóstico (Setas Cima/Baixo navegam | Enter/Espaço ou Esquerda/Direita altera ou cicla | Shift+Enter retrocede | Ctrl+Enter abre lista pesquisável)",
        )
        root_sizer.Add(lbl_head, 0, wx.ALL | wx.EXPAND, 6)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Lista de Configurações do Echosphere Studio")
        self.list_ctrl.InsertColumn(0, "Opção de Configuração", width=340)
        self.list_ctrl.InsertColumn(1, "Valor Atual", width=380)
        self.list_ctrl.InsertColumn(2, "Instrução / Atalho", width=420)

        root_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        btn_bar = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_activate = wx.Button(self, label="&Alterar / Executar Selecionado (Enter)")
        self.btn_dropdown = wx.Button(self, label="Abrir &Menu de Opções (Ctrl+Enter)")
        self.btn_bug = wx.Button(self, label="Marcar &Bug na Caixa-Preta (F12)")

        btn_bar.Add(self.btn_activate, 0, wx.RIGHT, 6)
        btn_bar.Add(self.btn_dropdown, 0, wx.RIGHT, 6)
        btn_bar.Add(self.btn_bug, 0)
        root_sizer.Add(btn_bar, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.SetSizer(root_sizer)

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda e: e.Skip() if e.GetKeyCode() == wx.WXK_TAB else None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

        self.btn_activate.Bind(wx.EVT_BUTTON, lambda e: self.activate_selected(direction=1))
        self.btn_dropdown.Bind(wx.EVT_BUTTON, lambda e: self.open_dropdown_for_selected())
        self.btn_bug.Bind(wx.EVT_BUTTON, lambda e: self.controller.flag_user_bug("Bug reportado no painel Configurações"))

    def focus_main_control(self, announce: bool = True, deferred: bool = False) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        if deferred:
            schedule_safe_focus(self.list_ctrl)
        else:
            self.list_ctrl.SetFocus()
        self.select_row(self.selected_idx, announce=announce)

    def select_row(self, idx: int, announce: bool = True) -> None:
        items = self._build_items_model()
        if not items:
            return
        self.selected_idx = max(0, min(len(items) - 1, int(idx)))
        self._updating_ui = True
        try:
            for r in range(self.list_ctrl.GetItemCount()):
                if r != self.selected_idx:
                    self.list_ctrl.SetItemState(r, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
            self.list_ctrl.Select(self.selected_idx)
            self.list_ctrl.Focus(self.selected_idx)
            self.list_ctrl.EnsureVisible(self.selected_idx)
        finally:
            self._updating_ui = False
        if announce:
            self.announce_current_item()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        event.Skip()

    def _sync_device_indices_from_settings(self) -> None:
        s = self.controller.project.settings
        dev_names = ["Padrão do Sistema Windows"] + [
            str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(self.audio_devices)
        ]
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

        self.main_device_idx = _match_idx(main_saved, self.main_device_idx)
        self.monitor_device_idx = _match_idx(mon_saved, self.monitor_device_idx)

    def _refresh_elevenlabs_bg_if_needed(self) -> None:
        if self._fetching_eleven_bg:
            return
        if not bm.state.elevenlabs.has_api_key():
            return
        if getattr(bm.state.elevenlabs, "_cached_subscription_info", None) is not None:
            return

        self._fetching_eleven_bg = True

        def _worker() -> None:
            try:
                live_st = bm.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=True)

                def _apply() -> None:
                    self._fetching_eleven_bg = False
                    if not self:
                        return
                    self.eleven_status = live_st
                    self._populate_rows()

                wx.CallAfter(_apply)
            except Exception:
                self._fetching_eleven_bg = False

        threading.Thread(target=_worker, daemon=True).start()

    def sync_from_project(self) -> None:
        try:
            dev_resp = bm.get_audio_devices()
            self.audio_devices = dev_resp.get("output_devices", []) or dev_resp.get("devices", []) or []
        except Exception:
            self.audio_devices = []

        self._sync_device_indices_from_settings()

        try:
            self.eleven_status = bm.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=False)
        except Exception:
            self.eleven_status = {}

        self._refresh_elevenlabs_bg_if_needed()

        try:
            b_resp = bm.api_list_project_backups(active_panel="SETTINGS")
            self.backups = b_resp.get("backups", []) or []
        except Exception:
            self.backups = []

        self._populate_rows()

    def _get_autosave_label(self) -> str:
        s = self.controller.project.settings
        if not s.auto_save_enabled:
            return "Desativado (Apenas Manual com Ctrl+S)"
        if s.auto_save_interval_sec <= 0:
            return "Contínuo a cada alteração (0s)"
        return f"A cada {s.auto_save_interval_sec} segundos"

    def _get_current_autosave_mode_idx(self) -> int:
        s = self.controller.project.settings
        if not s.auto_save_enabled:
            return len(AUTOSAVE_MODES) - 1
        interval = max(0, int(s.auto_save_interval_sec))
        for idx, m in enumerate(AUTOSAVE_MODES):
            if m["enabled"] and int(m["interval"]) == interval:
                return idx
        return 0

    def _build_items_model(self) -> List[Dict[str, str]]:
        proj = self.controller.project
        s = proj.settings

        dev_names = ["Padrão do Sistema Windows"] + [str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(self.audio_devices)]
        out_label = dev_names[self.main_device_idx % len(dev_names)]
        mon_label = dev_names[self.monitor_device_idx % len(dev_names)]

        sub = self.eleven_status.get("subscription") or {}
        key_configured = bool(self.eleven_status.get("api_key_configured") or s.elevenlabs_api_key_configured)
        raw_masked = self.eleven_status.get("masked_key") or self.eleven_status.get("masked_api_key")
        if key_configured and raw_masked and raw_masked != "NÃO_CONFIGURADA":
            masked_key = f"Configurada ({raw_masked})"
        elif key_configured:
            masked_key = "Configurada"
        else:
            masked_key = "Não configurada (Modo Offline)"

        char_used = sub.get("character_count", self.eleven_status.get("character_count", 0))
        char_limit = sub.get("character_limit", self.eleven_status.get("character_limit", 10000))
        rem_credits = sub.get("remaining_credits", max(0, int(char_limit) - int(char_used)))
        tier_str = sub.get("tier") or self.eleven_status.get("tier") or "free"
        quota_str = f"{rem_credits} disponíveis de {char_limit} créditos ({char_used} usados — {tier_str})"

        q_mode = s.elevenlabs_quality_mode
        q_label = "Modo Estúdio Dramático Eleven v4 (1x crédito)" if q_mode == "STUDIO_V3" else "Modo Rascunho Eleven v4 Turbo (0.5x crédito)"

        theme = self.controller.read_draft("color-scheme") or "system"
        if self.backups:
            self.selected_backup_idx = max(0, min(len(self.backups) - 1, self.selected_backup_idx))
            bk = self.backups[self.selected_backup_idx]
            bk_name = bk.get("backup_id") or bk.get("filename") or "backup"
            bk_label = f"{bk_name} ({self.selected_backup_idx + 1} de {len(self.backups)})"
        else:
            bk_label = "Nenhum ponto de restauração disponível ainda"

        return [
            {
                "id": "DEBUG_MODE",
                "title": "1. Modo Debug & Caixa-Preta (Agent Flight Recorder)",
                "value": "ATIVADO (logs/telemetry.db)" if s.agent_diagnostic_enabled else "DESATIVADO",
                "hint": "Enter/Espaço alterna | Ctrl+Shift+D em qualquer painel",
            },
            {
                "id": "SMART_DUCKING",
                "title": "2. Smart Ducking nas Falas do NVDA",
                "value": "ATIVADO (Enxuto durante reprodução)" if s.smart_ducking_announcements else "DESATIVADO",
                "hint": "Enter/Espaço ativa ou desativa",
            },
            {
                "id": "EARCONS",
                "title": "3. Bipes Acústicos de Feedback (Earcons)",
                "value": "ATIVADOS" if s.earcons_enabled else "DESATIVADOS",
                "hint": "Enter/Espaço ativa ou desativa bipes de confirmação",
            },
            {
                "id": "SPLIT_MONITORING",
                "title": "4. Split-Monitoring (Separar NVDA e Mixagem)",
                "value": "ATIVADO" if s.split_monitoring_enabled else "DESATIVADO",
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
                "value": THEME_LABELS.get(theme, theme),
                "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla | Ctrl+Enter abre lista pesquisável",
            },
            {
                "id": "AUTOSAVE_MODE",
                "title": "11. Modo de Salvamento Automático Silencioso",
                "value": self._get_autosave_label(),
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
                "value": f"{int(getattr(s, 'continuous_preroll_ms', 0) or 0)} ms",
                "hint": "Enter/Shift+Enter ou Setas Esq/Dir cicla (0 a 5000 ms) | Ctrl+Enter lista",
            },
        ]

    def _populate_rows(self) -> None:
        self._updating_ui = True
        try:
            items = self._build_items_model()
            self.selected_idx = max(0, min(len(items) - 1, self.selected_idx))

            # Atualiza linhas in-place quando a contagem já coincide para não disparar eventos MSAA de destruição/recriação que cortam a fala do NVDA
            if self.list_ctrl.GetItemCount() == len(items):
                for idx, item in enumerate(items):
                    self.list_ctrl.SetItem(idx, 0, item["title"])
                    self.list_ctrl.SetItem(idx, 1, item["value"])
                    self.list_ctrl.SetItem(idx, 2, item["hint"])
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, item in enumerate(items):
                    row = self.list_ctrl.InsertItem(idx, item["title"])
                    self.list_ctrl.SetItem(row, 1, item["value"])
                    self.list_ctrl.SetItem(row, 2, item["hint"])

            if self.list_ctrl.GetFirstSelected() != self.selected_idx:
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        items = self._build_items_model()
        if 0 <= idx < len(items):
            self.selected_idx = idx
            it = items[idx]
            self.controller.announce(f"{it['title']}: {it['value']}. {it['hint']}")
        event.Skip()

    def announce_current_item(self) -> None:
        items = self._build_items_model()
        if 0 <= self.selected_idx < len(items):
            it = items[self.selected_idx]
            self.controller.announce(f"{it['title']}: {it['value']}. {it['hint']}")

    def _apply_audio_device_selection(self, is_monitor: bool, idx: int) -> None:
        dev_names = ["Padrão do Sistema Windows"] + [
            str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(self.audio_devices)
        ]
        clean_idx = idx % len(dev_names)
        chosen_label = dev_names[clean_idx]
        dev_id: Optional[int] = None
        if clean_idx > 0 and (clean_idx - 1) < len(self.audio_devices):
            dev_id = int(self.audio_devices[clean_idx - 1].get("id", 0))

        if is_monitor:
            self.monitor_device_idx = clean_idx
            resp = bm.configure_split_monitoring(
                bm.SplitMonitoringRequest(
                    monitor_device_id=dev_id,
                    monitor_device_name=chosen_label,
                    reset_monitor_default=(clean_idx == 0),
                )
            )
        else:
            self.main_device_idx = clean_idx
            resp = bm.configure_split_monitoring(
                bm.SplitMonitoringRequest(
                    main_device_id=dev_id,
                    main_device_name=chosen_label,
                    reset_main_default=(clean_idx == 0),
                )
            )
        self._populate_rows()
        self.controller.announce(
            resp.get("spoken")
            or (f"Saída de monitoração: {chosen_label}" if is_monitor else f"Placa de som principal: {chosen_label}")
        )

    def apply_visual_theme(self, theme_id: str) -> None:
        top = self.GetTopLevelParent()
        if not top:
            return
        if theme_id == "dark":
            bg = wx.Colour(24, 26, 31)
            fg = wx.Colour(240, 244, 248)
            list_bg = wx.Colour(18, 20, 24)
        elif theme_id == "light":
            bg = wx.Colour(255, 255, 255)
            fg = wx.Colour(17, 17, 17)
            list_bg = wx.Colour(250, 250, 250)
        else:
            bg = wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)
            fg = wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT)
            list_bg = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW)

        def _apply_recursive(win: wx.Window) -> None:
            if not win:
                return
            try:
                if isinstance(win, (wx.ListCtrl, wx.ListBox)):
                    win.SetBackgroundColour(list_bg)
                    win.SetForegroundColour(fg)
                elif isinstance(win, (wx.TextCtrl, wx.Choice)):
                    win.SetBackgroundColour(list_bg)
                    win.SetForegroundColour(fg)
                elif isinstance(win, (wx.Button, wx.CheckBox, wx.StaticText, wx.Panel)):
                    win.SetBackgroundColour(bg)
                    win.SetForegroundColour(fg)
                else:
                    win.SetBackgroundColour(bg)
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

    def activate_selected(self, direction: int = 1) -> None:
        items = self._build_items_model()
        if not (0 <= self.selected_idx < len(items)):
            return
        item_id = items[self.selected_idx]["id"]
        s = self.controller.project.settings

        if item_id == "DEBUG_MODE":
            self.controller.toggle_telemetry()
            self._populate_rows()
        elif item_id == "SMART_DUCKING":
            s.smart_ducking_announcements = not s.smart_ducking_announcements
            self.controller.sync_autosave_state()
            self._populate_rows()
            self.controller.announce(
                f"Smart Ducking {'ATIVADO' if s.smart_ducking_announcements else 'DESATIVADO'}."
            )
        elif item_id == "EARCONS":
            s.earcons_enabled = not s.earcons_enabled
            self.controller.sync_autosave_state()
            self._populate_rows()
            self.controller.announce(
                f"Bipes Acústicos {'ATIVADOS' if s.earcons_enabled else 'DESATIVADOS'}."
            )
        elif item_id == "SPLIT_MONITORING":
            resp = bm.configure_split_monitoring(
                bm.SplitMonitoringRequest(enabled=not s.split_monitoring_enabled)
            )
            self._populate_rows()
            self.controller.announce(resp.get("spoken") or "Split-Monitoring atualizado.")
        elif item_id == "OUTPUT_DEVICE":
            total = 1 + len(self.audio_devices)
            self._apply_audio_device_selection(is_monitor=False, idx=(self.main_device_idx + direction) % total)
        elif item_id == "MONITOR_DEVICE":
            total = 1 + len(self.audio_devices)
            self._apply_audio_device_selection(is_monitor=True, idx=(self.monitor_device_idx + direction) % total)
        elif item_id == "ELEVEN_API_KEY":
            self._prompt_api_key()
        elif item_id == "ELEVEN_QUALITY":
            resp = bm.update_elevenlabs_config(
                bm.ElevenLabsConfigRequest(direction=direction, active_panel="SETTINGS")
            )
            self._populate_rows()
            self.controller.announce(resp.get("spoken") or "Modo de qualidade alterado.")
        elif item_id == "ELEVEN_QUOTA":
            self.eleven_status = bm.get_elevenlabs_status(active_panel="SETTINGS", fetch_live=True)
            self._populate_rows()
            self.controller.announce(self.eleven_status.get("spoken") or "Status ElevenLabs atualizado.")
        elif item_id == "VISUAL_THEME":
            cur = self.controller.read_draft("color-scheme") or "system"
            cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
            nxt = THEME_CYCLE[(cur_idx + direction) % len(THEME_CYCLE)]
            self.controller.write_draft("color-scheme", nxt)
            self.apply_visual_theme(nxt)
            self._populate_rows()
            self.controller.announce(f"Tema visual alterado para: {THEME_LABELS[nxt]}.")
        elif item_id == "AUTOSAVE_MODE":
            resp = bm.api_update_autosave_config(
                bm.AutoSaveConfigRequest(direction=direction, active_panel="SETTINGS")
            )
            self._populate_rows()
            self.controller.announce(resp.get("spoken") or f"Salvamento automático: {self._get_autosave_label()}")
        elif item_id == "BACKUP_CYCLE":
            if not self.backups:
                self.controller.announce("Nenhum ponto de restauração disponível.")
                return
            self.selected_backup_idx = (self.selected_backup_idx + direction) % len(self.backups)
            self._populate_rows()
            bk = self.backups[self.selected_backup_idx]
            bk_name = bk.get("backup_id") or bk.get("filename") or "backup"
            self.controller.announce(
                f"Ponto de restauração selecionado ({self.selected_backup_idx + 1} de {len(self.backups)}): {bk_name}"
            )
        elif item_id == "BACKUP_RESTORE":
            if not self.backups:
                self.controller.announce("Nenhum ponto de restauração disponível para restaurar.")
                return
            bk = self.backups[self.selected_backup_idx]
            bk_id = bk.get("backup_id") or bk.get("filename") or "latest"
            resp = bm.api_restore_project_backup(
                bm.BackupRestoreRequest(backup_id=str(bk_id), active_panel="SETTINGS")
            )
            self.sync_from_project()
            self.controller.announce(resp.get("spoken") or "Backup restaurado.")
        elif item_id == "FLAG_BUG":
            self.controller.flag_user_bug("Marcador acionado nas Configurações")
        elif item_id == "CONTINUOUS_PREROLL":
            opts = (0, 1000, 2000, 3000, 5000)
            cur = int(getattr(self.controller.project.settings, "continuous_preroll_ms", 0) or 0)
            cur_i = min(range(len(opts)), key=lambda i: abs(opts[i] - cur))
            nxt = opts[(cur_i + direction) % len(opts)]
            self.controller.project.settings.continuous_preroll_ms = nxt
            self.controller.state.auto_save(reason="CONTINUOUS_PREROLL")
            self._populate_rows()
            self.controller.announce(f"Pré-roll na reprodução contínua: {nxt} ms ({nxt / 1000.0:.1f} segundos).")

    def _prompt_api_key(self) -> None:
        dlg = wx.PasswordEntryDialog(
            self.GetTopLevelParent(),
            "Cole sua chave da ElevenLabs (xi-api-key). Deixe em branco para limpar:",
            "Configurar Chave ElevenLabs (ELEVENLABS_API_KEY)",
            "",
        )
        self.controller.record_focus_change("elevenlabs-api-key-dialog", "SETTINGS")
        if dlg.ShowModal() == wx.ID_OK:
            key_val = dlg.GetValue().strip()
            resp = bm.update_elevenlabs_config(
                bm.ElevenLabsConfigRequest(api_key=key_val, active_panel="SETTINGS")
            )
            self.sync_from_project()
            self.controller.announce(resp.get("spoken") or "Chave ElevenLabs atualizada.")
        dlg.Destroy()
        self.focus_main_control(announce=False, deferred=True)

    def _show_cycle_dropdown(self, title: str, dd_items: List[CycleDropdownItem], cur_idx: int, on_select: Any) -> None:
        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title=title,
            items=dd_items,
            initial_selected_idx=cur_idx,
            origin_element_id="settings-focus-zone",
            origin_control=self.list_ctrl,
            on_select=on_select,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_dropdown_for_selected(self) -> None:
        items = self._build_items_model()
        if not (0 <= self.selected_idx < len(items)):
            return
        item_id = items[self.selected_idx]["id"]

        if item_id in ("OUTPUT_DEVICE", "MONITOR_DEVICE"):
            is_mon = item_id == "MONITOR_DEVICE"
            dev_names = ["Padrão do Sistema Windows"] + [
                str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(self.audio_devices)
            ]
            cur_idx = (self.monitor_device_idx if is_mon else self.main_device_idx) % len(dev_names)
            dd_items = [CycleDropdownItem(id=str(i), label=lbl, is_current=(i == cur_idx)) for i, lbl in enumerate(dev_names)]
            self._show_cycle_dropdown(
                "Selecionar Dispositivo de Áudio",
                dd_items,
                cur_idx,
                lambda it: self._apply_audio_device_selection(is_monitor=is_mon, idx=int(it.id)),
            )
            return

        if item_id == "ELEVEN_QUALITY":
            cur = self.controller.project.settings.elevenlabs_quality_mode
            modes = [
                ("DRAFT_FLASH", "Modo Rascunho Eleven v4 Turbo (0.5x crédito)"),
                ("STUDIO_V3", "Modo Estúdio Dramático Eleven v4 (1x crédito)"),
            ]
            cur_idx = 1 if cur == "STUDIO_V3" else 0
            dd_items = [CycleDropdownItem(id=m_id, label=m_lbl, is_current=(m_id == cur)) for m_id, m_lbl in modes]

            def _on_q(it: CycleDropdownItem) -> None:
                resp = bm.update_elevenlabs_config(bm.ElevenLabsConfigRequest(quality_mode=it.id, active_panel="SETTINGS"))
                self._populate_rows()
                self.controller.announce(resp.get("spoken") or f"Modo: {it.label}")

            self._show_cycle_dropdown("Motor de Qualidade ElevenLabs", dd_items, cur_idx, _on_q)
            return

        if item_id == "VISUAL_THEME":
            cur = self.controller.read_draft("color-scheme") or "system"
            cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
            dd_items = [CycleDropdownItem(id=k, label=THEME_LABELS[k], is_current=(k == cur)) for k in THEME_CYCLE]

            def _on_theme(it: CycleDropdownItem) -> None:
                self.controller.write_draft("color-scheme", it.id)
                self.apply_visual_theme(it.id)
                self._populate_rows()
                self.controller.announce(f"Tema visual: {it.label}.")

            self._show_cycle_dropdown("Selecionar Tema Visual", dd_items, cur_idx, _on_theme)
            return

        if item_id == "AUTOSAVE_MODE":
            cur_as_idx = self._get_current_autosave_mode_idx()
            dd_items = [
                CycleDropdownItem(id=m["id"], label=m["label"], payload=m, is_current=(idx == cur_as_idx))
                for idx, m in enumerate(AUTOSAVE_MODES)
            ]

            def _on_as(it: CycleDropdownItem) -> None:
                m = it.payload
                resp = bm.api_update_autosave_config(
                    bm.AutoSaveConfigRequest(enabled=m["enabled"], interval_sec=m["interval"], active_panel="SETTINGS")
                )
                self._populate_rows()
                self.controller.announce(resp.get("spoken") or f"Salvamento automático: {it.label}")

            self._show_cycle_dropdown("Modo de Salvamento Automático", dd_items, cur_as_idx, _on_as)
            return

        if item_id == "BACKUP_CYCLE" and self.backups:
            dd_items = [
                CycleDropdownItem(
                    id=str(i),
                    label=str(b.get("backup_id") or b.get("filename") or f"Backup {i + 1}"),
                    is_current=(i == self.selected_backup_idx),
                )
                for i, b in enumerate(self.backups)
            ]

            def _on_bk(it: CycleDropdownItem) -> None:
                self.selected_backup_idx = int(it.id)
                self._populate_rows()
                self.controller.announce(f"Backup selecionado: {it.label}")

            self._show_cycle_dropdown("Selecionar Ponto de Restauração (Backup)", dd_items, self.selected_backup_idx, _on_bk)
            return

        if item_id == "CONTINUOUS_PREROLL":
            opts = (0, 1000, 2000, 3000, 5000)
            cur = int(getattr(self.controller.project.settings, "continuous_preroll_ms", 0) or 0)
            cur_i = min(range(len(opts)), key=lambda i: abs(opts[i] - cur))
            dd_items = [CycleDropdownItem(id=str(v), label=f"{v} ms ({v / 1000.0:.1f}s)", is_current=(i == cur_i)) for i, v in enumerate(opts)]
            def _on_pre(it: CycleDropdownItem) -> None:
                v = int(it.id)
                self.controller.project.settings.continuous_preroll_ms = v
                self.controller.state.auto_save(reason="CONTINUOUS_PREROLL")
                self._populate_rows(); self.controller.announce(f"Pré-roll na reprodução contínua: {v} ms.")
            self._show_cycle_dropdown("Selecionar Pré-Roll na Reprodução Contínua", dd_items, cur_i, _on_pre)
            return

        self.activate_selected(direction=1)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        if not self.handle_key_event(
            event.GetKeyCode(), event.ControlDown(), event.AltDown(), event.ShiftDown(), is_repeat=is_auto_repeat(event)
        ):
            event.Skip()

    def handle_key_event(
        self, key_code: int, ctrl: bool = False, alt: bool = False, shift: bool = False, is_repeat: bool = False
    ) -> bool:
        if is_repeat and key_code not in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN):
            return True
        items = self._build_items_model()
        total = len(items)
        if total == 0:
            return False

        if key_code == wx.WXK_ESCAPE and not ctrl and not alt:
            frame = self.GetTopLevelParent()
            if hasattr(frame, "switch_to_panel"):
                frame.switch_to_panel("SCRIPT", announce=False)
                self.controller.announce("De volta ao Roteiro Vivo.")
            return True

        nav_targets = {
            wx.WXK_DOWN: min(total - 1, self.selected_idx + 1),
            wx.WXK_UP: max(0, self.selected_idx - 1),
            wx.WXK_HOME: 0,
            wx.WXK_END: total - 1,
            wx.WXK_PAGEDOWN: min(total - 1, self.selected_idx + 5),
            wx.WXK_PAGEUP: max(0, self.selected_idx - 5),
        }
        if key_code in nav_targets and not ctrl and not alt:
            self.select_row(nav_targets[key_code], announce=True)
            return True

        if key_code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE) and not alt:
            if ctrl:
                self.open_dropdown_for_selected()
            else:
                self.activate_selected(direction=-1 if shift else 1)
            return True

        if key_code in (wx.WXK_LEFT, wx.WXK_RIGHT) and not ctrl and not alt and 0 <= self.selected_idx < total:
            if items[self.selected_idx]["id"] in (
                "DEBUG_MODE",
                "SMART_DUCKING",
                "EARCONS",
                "SPLIT_MONITORING",
                "OUTPUT_DEVICE",
                "MONITOR_DEVICE",
                "ELEVEN_QUALITY",
                "VISUAL_THEME",
                "AUTOSAVE_MODE",
                "BACKUP_CYCLE",
                "CONTINUOUS_PREROLL",
            ):
                self.activate_selected(direction=-1 if key_code == wx.WXK_LEFT else 1)
                return True

        if key_code == ord("H") and not ctrl and not alt and not shift:
            self.announce_current_item()
            return True

        return False

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_act = wx.NewIdRef()
        id_prev = wx.NewIdRef()
        id_drop = wx.NewIdRef()
        id_bug = wx.NewIdRef()

        menu.Append(id_act, "Executar / Avançar Opção\tEnter")
        menu.Append(id_prev, "Retroceder Opção\tShift+Enter")
        menu.Append(id_drop, "Abrir Menu Pesquisável da Opção...\tCtrl+Enter")
        menu.AppendSeparator()
        menu.Append(id_bug, "Marcar Bug na Caixa-Preta\tF12")

        self.Bind(wx.EVT_MENU, lambda e: self.activate_selected(1), id=id_act)
        self.Bind(wx.EVT_MENU, lambda e: self.activate_selected(-1), id=id_prev)
        self.Bind(wx.EVT_MENU, lambda e: self.open_dropdown_for_selected(), id=id_drop)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.flag_user_bug("Menu de contexto nas Configurações"), id=id_bug)

        self.PopupMenu(menu)
        menu.Destroy()
