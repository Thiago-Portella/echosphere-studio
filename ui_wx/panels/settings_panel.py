"""Painel 5: Configurações, Áudio, ElevenLabs & Modo Debug (SettingsPanel — Alt+5) em wxPython."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem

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

        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_head = wx.StaticText(
            self,
            label="Configurações & Diagnóstico (Setas Cima/Baixo navegam | Enter/Espaço altera ou cicla | Shift+Enter retrocede | Ctrl+Enter abre lista pesquisável)",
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
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda e: None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

        self.btn_activate.Bind(wx.EVT_BUTTON, lambda e: self.activate_selected(direction=1))
        self.btn_dropdown.Bind(wx.EVT_BUTTON, lambda e: self.open_dropdown_for_selected())
        self.btn_bug.Bind(wx.EVT_BUTTON, lambda e: self.controller.flag_user_bug("Bug reportado no painel Configurações"))

    def focus_main_control(self) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        self.list_ctrl.SetFocus()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        event.Skip()

    def sync_from_project(self) -> None:
        try:
            dev_resp = bm.get_audio_devices()
            self.audio_devices = dev_resp.get("output_devices", []) or dev_resp.get("devices", []) or []
        except Exception:
            self.audio_devices = []

        try:
            self.eleven_status = bm.get_elevenlabs_status(active_panel="SETTINGS")
        except Exception:
            self.eleven_status = {}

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

    def _build_items_model(self) -> List[Dict[str, str]]:
        proj = self.controller.project
        s = proj.settings

        dev_names = ["Padrão do Sistema Windows"] + [str(d.get("name", f"Dispositivo {i}")) for i, d in enumerate(self.audio_devices)]
        out_label = dev_names[self.main_device_idx % len(dev_names)]
        mon_label = dev_names[self.monitor_device_idx % len(dev_names)]

        key_configured = bool(self.eleven_status.get("api_key_configured") or s.elevenlabs_api_key_configured)
        masked_key = self.eleven_status.get("masked_api_key") or ("Configurada" if key_configured else "Não configurada (Modo Offline)")
        char_used = self.eleven_status.get("character_count", 0)
        char_limit = self.eleven_status.get("character_limit", 10000)
        quota_str = f"{char_used} / {char_limit} caracteres ({self.eleven_status.get('tier', 'free')})"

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
                "value": "ATIVADO (logs/latest_session.jsonl)" if s.agent_diagnostic_enabled else "DESATIVADO",
                "hint": "Enter alterna | Ctrl+Shift+D em qualquer painel",
            },
            {
                "id": "SMART_DUCKING",
                "title": "2. Smart Ducking nas Falas do NVDA",
                "value": "ATIVADO (Enxuto durante reprodução)" if s.smart_ducking_announcements else "DESATIVADO",
                "hint": "Enter ativa ou desativa",
            },
            {
                "id": "EARCONS",
                "title": "3. Bipes Acústicos de Feedback (Earcons)",
                "value": "ATIVADOS" if s.earcons_enabled else "DESATIVADOS",
                "hint": "Enter ativa ou desativa bipes de confirmação",
            },
            {
                "id": "SPLIT_MONITORING",
                "title": "4. Split-Monitoring (Separar NVDA e Mixagem)",
                "value": "ATIVADO" if s.split_monitoring_enabled else "DESATIVADO",
                "hint": "Enter ativa ou desativa roteamento duplo",
            },
            {
                "id": "OUTPUT_DEVICE",
                "title": "5. Placa de Som Principal (Saída da Mixagem)",
                "value": out_label,
                "hint": "Enter/Shift+Enter cicla | Ctrl+Enter abre lista pesquisável",
            },
            {
                "id": "MONITOR_DEVICE",
                "title": "6. Saída Secundária de Monitoração / Cues",
                "value": mon_label,
                "hint": "Enter/Shift+Enter cicla | Ctrl+Enter abre lista pesquisável",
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
                "hint": "Enter/Shift+Enter cicla | Ctrl+Enter abre lista pesquisável",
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
                "hint": "Enter/Shift+Enter cicla | Ctrl+Enter abre lista pesquisável",
            },
            {
                "id": "AUTOSAVE_MODE",
                "title": "11. Modo de Salvamento Automático Silencioso",
                "value": self._get_autosave_label(),
                "hint": "Enter/Shift+Enter cicla | Ctrl+Enter abre lista pesquisável",
            },
            {
                "id": "BACKUP_CYCLE",
                "title": "12. Ponto de Restauração Automático (Backup)",
                "value": bk_label,
                "hint": "Enter/Shift+Enter cicla backups | Ctrl+Enter abre lista",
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
                "id": "SFX_LIBRARY_FOLDER",
                "title": "15. Pasta da Biblioteca de Áudio / SFX",
                "value": (
                    s.sfx_library_folders[0]
                    if getattr(s, "sfx_library_folders", None)
                    else r"G:\Meu Drive\coisas do thiago\midias"
                ),
                "hint": "Enter abre seletor de pasta e reindexa sua biblioteca de áudio",
            },
        ]

    def _populate_rows(self) -> None:
        self._updating_ui = True
        try:
            items = self._build_items_model()
            self.list_ctrl.DeleteAllItems()
            for idx, item in enumerate(items):
                row = self.list_ctrl.InsertItem(idx, item["title"])
                self.list_ctrl.SetItem(row, 1, item["value"])
                self.list_ctrl.SetItem(row, 2, item["hint"])

            self.selected_idx = max(0, min(len(items) - 1, self.selected_idx))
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
            self.main_device_idx = (self.main_device_idx + direction) % total
            self._populate_rows()
            it = self._build_items_model()[self.selected_idx]
            self.controller.announce(f"Placa de som principal: {it['value']}")
        elif item_id == "MONITOR_DEVICE":
            total = 1 + len(self.audio_devices)
            self.monitor_device_idx = (self.monitor_device_idx + direction) % total
            self._populate_rows()
            it = self._build_items_model()[self.selected_idx]
            self.controller.announce(f"Saída de monitoração: {it['value']}")
        elif item_id == "ELEVEN_API_KEY":
            self._prompt_api_key()
        elif item_id == "ELEVEN_QUALITY":
            resp = bm.update_elevenlabs_config(
                bm.ElevenLabsConfigRequest(direction=direction, active_panel="SETTINGS")
            )
            self.sync_from_project()
            self.controller.announce(resp.get("spoken") or "Modo de qualidade alterado.")
        elif item_id == "ELEVEN_QUOTA":
            self.eleven_status = bm.get_elevenlabs_status(active_panel="SETTINGS")
            self._populate_rows()
            self.controller.announce(self.eleven_status.get("spoken") or "Status ElevenLabs atualizado.")
        elif item_id == "VISUAL_THEME":
            cur = self.controller.read_draft("color-scheme") or "system"
            cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
            nxt = THEME_CYCLE[(cur_idx + direction) % len(THEME_CYCLE)]
            self.controller.write_draft("color-scheme", nxt)
            self._populate_rows()
            self.controller.announce(f"Tema visual alterado para: {THEME_LABELS[nxt]}")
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
        elif item_id == "SFX_LIBRARY_FOLDER":
            self.open_sfx_library_folder_dialog()

    def open_sfx_library_folder_dialog(self) -> None:
        from ui_wx.dialogs.project_dialogs import SfxLibraryFolderDialog

        def _after_change(_res: Dict[str, Any]) -> None:
            self.sync_from_project()

        dlg = SfxLibraryFolderDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            origin_control=self.list_ctrl,
            origin_panel="SETTINGS",
            on_done=_after_change,
        )
        dlg.ShowModal()
        dlg.Destroy()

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
        self.focus_main_control()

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
            dd_items = [
                CycleDropdownItem(id=str(i), label=lbl, is_current=(i == cur_idx))
                for i, lbl in enumerate(dev_names)
            ]

            def _on_dev(it: CycleDropdownItem) -> None:
                if is_mon:
                    self.monitor_device_idx = int(it.id)
                else:
                    self.main_device_idx = int(it.id)
                self._populate_rows()
                self.controller.announce(f"Dispositivo selecionado: {it.label}")

            dlg = CycleDropdownDialog(
                parent=self.GetTopLevelParent(),
                controller=self.controller,
                title="Selecionar Dispositivo de Áudio",
                items=dd_items,
                initial_selected_idx=cur_idx,
                origin_element_id="settings-focus-zone",
                origin_control=self.list_ctrl,
                on_select=_on_dev,
            )
            dlg.ShowModal()
            dlg.Destroy()
            return

        if item_id == "ELEVEN_QUALITY":
            cur = self.controller.project.settings.elevenlabs_quality_mode
            modes = [
                ("DRAFT_FLASH", "Modo Rascunho Eleven v4 Turbo (0.5x crédito)"),
                ("STUDIO_V3", "Modo Estúdio Dramático Eleven v4 (1x crédito)"),
            ]
            cur_idx = 1 if cur == "STUDIO_V3" else 0
            dd_items = [
                CycleDropdownItem(id=m_id, label=m_lbl, is_current=(m_id == cur))
                for m_id, m_lbl in modes
            ]

            def _on_q(it: CycleDropdownItem) -> None:
                resp = bm.update_elevenlabs_config(
                    bm.ElevenLabsConfigRequest(quality_mode=it.id, active_panel="SETTINGS")
                )
                self.sync_from_project()
                self.controller.announce(resp.get("spoken") or f"Modo: {it.label}")

            dlg = CycleDropdownDialog(
                parent=self.GetTopLevelParent(),
                controller=self.controller,
                title="Motor de Qualidade ElevenLabs",
                items=dd_items,
                initial_selected_idx=cur_idx,
                origin_element_id="settings-focus-zone",
                origin_control=self.list_ctrl,
                on_select=_on_q,
            )
            dlg.ShowModal()
            dlg.Destroy()
            return

        if item_id == "VISUAL_THEME":
            cur = self.controller.read_draft("color-scheme") or "system"
            cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
            dd_items = [
                CycleDropdownItem(id=k, label=THEME_LABELS[k], is_current=(k == cur))
                for k in THEME_CYCLE
            ]

            def _on_theme(it: CycleDropdownItem) -> None:
                self.controller.write_draft("color-scheme", it.id)
                self._populate_rows()
                self.controller.announce(f"Tema visual: {it.label}")

            dlg = CycleDropdownDialog(
                parent=self.GetTopLevelParent(),
                controller=self.controller,
                title="Selecionar Tema Visual",
                items=dd_items,
                initial_selected_idx=cur_idx,
                origin_element_id="settings-focus-zone",
                origin_control=self.list_ctrl,
                on_select=_on_theme,
            )
            dlg.ShowModal()
            dlg.Destroy()
            return

        if item_id == "AUTOSAVE_MODE":
            dd_items = [
                CycleDropdownItem(id=m["id"], label=m["label"], payload=m)
                for m in AUTOSAVE_MODES
            ]

            def _on_as(it: CycleDropdownItem) -> None:
                m = it.payload
                resp = bm.api_update_autosave_config(
                    bm.AutoSaveConfigRequest(
                        enabled=m["enabled"],
                        interval_sec=m["interval"],
                        active_panel="SETTINGS",
                    )
                )
                self._populate_rows()
                self.controller.announce(resp.get("spoken") or f"Salvamento automático: {it.label}")

            dlg = CycleDropdownDialog(
                parent=self.GetTopLevelParent(),
                controller=self.controller,
                title="Modo de Salvamento Automático",
                items=dd_items,
                initial_selected_idx=0,
                origin_element_id="settings-focus-zone",
                origin_control=self.list_ctrl,
                on_select=_on_as,
            )
            dlg.ShowModal()
            dlg.Destroy()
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

            dlg = CycleDropdownDialog(
                parent=self.GetTopLevelParent(),
                controller=self.controller,
                title="Selecionar Ponto de Restauração (Backup)",
                items=dd_items,
                initial_selected_idx=self.selected_backup_idx,
                origin_element_id="settings-focus-zone",
                origin_control=self.list_ctrl,
                on_select=_on_bk,
            )
            dlg.ShowModal()
            dlg.Destroy()
            return

        self.activate_selected(direction=1)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE) and not alt:
            if ctrl:
                self.open_dropdown_for_selected()
            else:
                self.activate_selected(direction=-1 if shift else 1)
            return

        event.Skip()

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
