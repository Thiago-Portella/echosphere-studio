# Role: controller
"""Janela Principal Nativa (wx.Frame) do Echosphere Studio."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional
import wx

from backend.version import APP_VERSION, get_version_info
from ui_wx.controller import PANEL_HELP, PANEL_LABELS, PANEL_ORDER, StudioController
from ui_wx.focus_guard import is_auto_repeat, is_window_alive, safe_focus, schedule_safe_focus, wx_keycode_to_name
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.project_dialogs import ImportAudioDialog, NewProjectDialog, OpenProjectDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.panels.mixer_panel import SceneMixerPanel
from ui_wx.panels.script_panel import ScriptTimelinePanel
from ui_wx.panels.settings_panel import SettingsPanel
from ui_wx.panels.vst_rack_panel import VstRackPanel

_LOGGER = logging.getLogger(__name__)
MODIFIER_KEYCODES = {wx.WXK_SHIFT, wx.WXK_CONTROL, wx.WXK_ALT, wx.WXK_WINDOWS_LEFT, wx.WXK_WINDOWS_RIGHT}


def keycode_to_name(code: int, unicode_key: int = 0) -> str:
    return wx_keycode_to_name(code, unicode_key=unicode_key, preserve_ascii_case=True)


class EchosphereMainFrame(wx.Frame):
    """Frame principal Win32/wxPython do Echosphere Studio."""

    def __init__(
        self,
        parent: Optional[wx.Window] = None,
        controller: Optional[StudioController] = None,
        debug_mode: bool = False,
    ) -> None:
        super().__init__(
            parent,
            title="Echosphere Studio — Estúdio de Áudio-Drama e Direção de Voz Acessível (NVDA Nativo)",
            size=(1340, 840),
        )
        self.SetName("Echosphere Studio")
        self.controller = controller or StudioController()
        self.controller.on_state_change = self._on_controller_state_change
        self.debug_mode = debug_mode
        if debug_mode or self.controller.project.settings.agent_diagnostic_enabled:
            try:
                self.controller.state.telemetry.set_enabled(True, reason="Modo Debug ativo")
            except Exception as exc:
                _LOGGER.debug("Fallback ao ativar telemetria na inicialização: %s", exc)
                self.controller.toggle_telemetry(enabled=True)

        self._changing_notebook_programmatically = False
        self._last_project_fingerprint: str = self._compute_project_fingerprint()
        self._last_autosave_ts: float = time.monotonic()

        self._build_menubar()
        self._build_body()
        self._build_statusbar()

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)

        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_timer_tick, self.timer)
        self.timer.Start(60)

        self.Centre(wx.BOTH)
        self._update_title_and_statusbar()

        schedule_safe_focus(self)
        wx.CallLater(50, self._initial_focus)

    def _initial_focus(self) -> None:
        if not is_window_alive(self):
            return
        self.script_panel.focus_main_control()
        proj = self.controller.project
        sc = self.script_panel.current_scene
        sc_name = sc.title if sc else "Cena 1"
        self.controller.announce(
            f"Echosphere Studio pronto. Projeto: {proj.title}. {sc_name}. Roteiro Vivo ativo.",
            priority="polite",
        )

    def _compute_project_fingerprint(self) -> str:
        try:
            proj = self.controller.project
            scenes = self.controller.get_all_scenes()
            lines_count = sum(len(s.lines) for s in scenes)
            return f"{proj.id}:{proj.title}:{len(scenes)}:{lines_count}:{proj.selected_line_id}"
        except Exception as exc:
            _LOGGER.debug("Erro ao calcular assinatura do projeto: %s", exc)
            return ""

    def _build_menubar(self) -> None:
        menubar = wx.MenuBar()

        # 1. Menu Arquivo
        menu_file = wx.Menu()
        id_new = menu_file.Append(wx.ID_NEW, "&Novo Projeto em Branco...\tCtrl+N")
        id_open = menu_file.Append(wx.ID_OPEN, "&Abrir Projeto (SQLite)...\tCtrl+O")
        id_save = menu_file.Append(wx.ID_SAVE, "&Salvar Projeto\tCtrl+S")
        id_export_audio = menu_file.Append(wx.ID_ANY, "&Exportar e Masterizar Áudio Final...\tCtrl+E")
        id_pub_meta = menu_file.Append(wx.ID_ANY, "&Ficha Técnica e Metadados de Publicação... (Alt+M)")
        id_export_json = menu_file.Append(wx.ID_ANY, "Exportar &Backup de Projeto (.echo.json)...")
        id_import_json = menu_file.Append(wx.ID_ANY, "I&mportar Backup de Projeto (.echo.json)...")
        id_exp_pack = menu_file.Append(wx.ID_ANY, "Exportar Pacote Portá&til (.echopack)...")
        id_imp_pack = menu_file.Append(wx.ID_ANY, "Importar Pacote &Portátil (.echopack)...")
        id_bible = menu_file.Append(wx.ID_ANY, "Importar Bíblia de E&lenco de Episódio...")
        menu_file.AppendSeparator()
        id_paste = menu_file.Append(wx.ID_ANY, "&Colar Roteiro Bruto (Múltiplas Cenas)... (N)")
        id_import_wav = menu_file.Append(wx.ID_ANY, "&Importar Áudio Externo (.wav/.mp3)... (I)")
        menu_file.AppendSeparator()
        id_exit = menu_file.Append(wx.ID_EXIT, "Sai&r\tAlt+F4")

        # 2. Menu Editar
        menu_edit = wx.Menu()
        id_undo = menu_edit.Append(wx.ID_UNDO, "&Desfazer\tCtrl+Z")
        id_undo_hist = menu_edit.Append(wx.ID_ANY, "&Histórico de Desfazer...\tCtrl+Shift+Z")
        id_redo = menu_edit.Append(wx.ID_REDO, "&Refazer\tCtrl+Y")
        menu_edit.AppendSeparator()
        id_palette = menu_edit.Append(wx.ID_ANY, "&Paleta de Comandos em Linguagem Natural... (/)")

        # 3. Menu Roteiro
        menu_script = wx.Menu()
        id_edit_line = menu_script.Append(wx.ID_ANY, "Editar &Texto da Fala Atual... (F)")
        id_edit_spk = menu_script.Append(wx.ID_ANY, "Trocar &Personagem da Fala Atual... (Shift+F)")
        id_read_comment = menu_script.Append(wx.ID_ANY, "&Ouvir Apenas o Comentário da Fala (Shift+H)")
        id_ins_after = menu_script.Append(wx.ID_ANY, "&Inserir Falas Abaixo... (Insert)")
        id_ins_before = menu_script.Append(wx.ID_ANY, "Inserir Falas &Acima... (Shift+Insert)")
        menu_script.AppendSeparator()
        id_gen_tts = menu_script.Append(wx.ID_ANY, "&Gerar Voz ElevenLabs (Fila em 2º Plano) (G)")
        id_new_take = menu_script.Append(wx.ID_ANY, "Gerar &Novo Take Inédito (Shift+G)")
        id_queue = menu_script.Append(wx.ID_ANY, "Consultar &Fila de Geração (U)")
        menu_script.AppendSeparator()
        id_scene_mgr = menu_script.Append(wx.ID_ANY, "Gerenciador Estrutural de &Cenas...\tAlt+C")
        id_scene_events = menu_script.Append(wx.ID_ANY, "Gerenciador de &Efeitos Sonoros da Cena... (E / Alt+2)")

        # 4. Menu Vozes e Elenco
        menu_voices = wx.Menu()
        id_my_voices = menu_voices.Append(wx.ID_ANY, "Catálogo: &Minhas Vozes ElevenLabs... (V)")
        id_comm_voices = menu_voices.Append(wx.ID_ANY, "Catálogo: &Biblioteca da Comunidade... (B)")
        id_voice_profile = menu_voices.Append(wx.ID_ANY, "&Construtor Guiado de Perfil Vocal... (Ctrl+P)")
        id_voice_tracks = menu_voices.Append(wx.ID_ANY, "&Gerenciador de Faixas de Voz da Fala (Coro/Camadas)... (Shift+L)")

        # 5. Menu Painéis
        menu_panels = wx.Menu()
        id_p1 = menu_panels.Append(wx.ID_ANY, "&1. Roteiro Vivo & Direção de Diálogo\tAlt+1")
        id_p2 = menu_panels.Append(wx.ID_ANY, "&2. Gerenciador Unificado de Efeitos Sonoros (SFX)...\tAlt+2")
        id_p3 = menu_panels.Append(wx.ID_ANY, "&3. Mixer Inteligente de 4 Camadas\tAlt+3")
        id_p4 = menu_panels.Append(wx.ID_ANY, "&4. Host Acessível de Plugins VST3 (60 Plugins)\tAlt+4")
        id_p5 = menu_panels.Append(wx.ID_ANY, "&5. Configurações & Diagnóstico\tAlt+5")
        menu_panels.AppendSeparator()
        id_cycle_panel = menu_panels.Append(wx.ID_ANY, "Selecionar Painel em &Lista Pesquisável...\tCtrl+F6")

        # 6. Menu Diagnóstico e Ajuda
        menu_help = wx.Menu()
        id_manual = menu_help.Append(wx.ID_ANY, "&Manual Interativo e Guia 'Como Fazer'...\tShift+F1")
        id_help_ctx = menu_help.Append(wx.ID_HELP, "Ouvir &Atalhos do Painel Atual\tF1")
        id_mix_health = menu_help.Append(wx.ID_ANY, "Ouvir Resumo de Saúde da Mi&xagem (H)")
        id_preflight = menu_help.Append(wx.ID_ANY, "Validador Pré-&Voo do Projeto...\tF9")
        id_flag_bug = menu_help.Append(wx.ID_ANY, "Marcar &Bug na Caixa-Preta (Flight Recorder)\tF12")
        menu_help.AppendSeparator()
        id_about_ver = menu_help.Append(wx.ID_ABOUT, f"&Sobre / Versão do Echosphere Studio (v{APP_VERSION})")

        menubar.Append(menu_file, "&Arquivo")
        menubar.Append(menu_edit, "&Editar")
        menubar.Append(menu_script, "&Roteiro")
        menubar.Append(menu_voices, "&Vozes e Elenco")
        menubar.Append(menu_panels, "&Painéis")
        menubar.Append(menu_help, "Aj&uda e Diagnóstico")

        self.SetMenuBar(menubar)

        self.Bind(wx.EVT_MENU, lambda e: self.open_new_project_dialog(), id_new)
        self.Bind(wx.EVT_MENU, lambda e: self.open_project_dialog(), id_open)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.save_project(), id_save)
        self.Bind(wx.EVT_MENU, lambda e: self.open_export_dialog(), id_export_audio)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_publication_metadata_dialog(), id_pub_meta)
        from ui_wx.studio_pro_actions import export_echopack_dialog, import_echopack_dialog, open_import_cast_bible_dialog, open_preflight_dialog, open_undo_history_dialog
        self.Bind(wx.EVT_MENU, lambda e: self.export_project_backup_dialog(), id_export_json)
        self.Bind(wx.EVT_MENU, lambda e: self.import_project_backup_dialog(), id_import_json)
        self.Bind(wx.EVT_MENU, lambda e: export_echopack_dialog(self), id_exp_pack)
        self.Bind(wx.EVT_MENU, lambda e: import_echopack_dialog(self), id_imp_pack)
        self.Bind(wx.EVT_MENU, lambda e: open_import_cast_bible_dialog(self), id_bible)
        self.Bind(wx.EVT_MENU, lambda e: open_undo_history_dialog(self), id_undo_hist)
        self.Bind(wx.EVT_MENU, lambda e: open_preflight_dialog(self), id_preflight)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_paste_script_dialog(), id_paste)
        self.Bind(wx.EVT_MENU, lambda e: self.open_import_audio_dialog(), id_import_wav)
        self.Bind(wx.EVT_MENU, lambda e: self.Close(), id_exit)

        self.Bind(wx.EVT_MENU, lambda e: self.controller.undo(), id_undo)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.redo(), id_redo)
        self.Bind(wx.EVT_MENU, lambda e: self.open_command_palette(), id_palette)

        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_line_edit_dialog(), id_edit_line)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_speaker_edit_dialog(), id_edit_spk)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.announce_line_comment(), id_read_comment)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_insert_lines_dialog("after"), id_ins_after)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_insert_lines_dialog("before"), id_ins_before)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.trigger_generation(force_new=False), id_gen_tts)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.trigger_generation(force_new=True), id_new_take)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.announce_queue_status(), id_queue)
        self.Bind(wx.EVT_MENU, lambda e: self.open_scene_manager_dialog(), id_scene_mgr)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel._open_markers_dropdown(), id_scene_events)

        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_voice_catalog_dialog("MY_VOICES"), id_my_voices)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_voice_catalog_dialog("COMMUNITY"), id_comm_voices)
        self.Bind(wx.EVT_MENU, lambda e: self.open_voice_profile_builder(), id_voice_profile)
        self.Bind(wx.EVT_MENU, lambda e: self.script_panel.open_voice_tracks_dialog(), id_voice_tracks)

        self.Bind(wx.EVT_MENU, lambda e: self.switch_to_panel("SCRIPT"), id_p1)
        self.Bind(wx.EVT_MENU, lambda e: self._open_unified_sfx_manager(), id_p2)
        self.Bind(wx.EVT_MENU, lambda e: self.switch_to_panel("MIXER"), id_p3)
        self.Bind(wx.EVT_MENU, lambda e: self.switch_to_panel("VST_RACK"), id_p4)
        self.Bind(wx.EVT_MENU, lambda e: self.switch_to_panel("SETTINGS"), id_p5)
        self.Bind(wx.EVT_MENU, lambda e: self.open_panel_dropdown(), id_cycle_panel)

        self.Bind(wx.EVT_MENU, lambda e: self.open_user_manual_dialog(), id_manual)
        self.Bind(wx.EVT_MENU, lambda e: self.announce_context_help(), id_help_ctx)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.request_mix_summary(), id_mix_health)
        self.Bind(wx.EVT_MENU, lambda e: self.controller.flag_user_bug("Acionado pelo menu"), id_flag_bug)
        self.Bind(wx.EVT_MENU, lambda e: self.announce_version_info(), id_about_ver)

    def _build_body(self) -> None:
        main_sizer = wx.BoxSizer(wx.VERTICAL)

        self.notebook = wx.Notebook(self, style=wx.NB_TOP)
        self.notebook.SetName("Painéis do Echosphere Studio")

        self.script_panel = ScriptTimelinePanel(self.notebook, controller=self.controller)
        self.mixer_panel = SceneMixerPanel(self.notebook, controller=self.controller)
        self.vst_panel = VstRackPanel(self.notebook, controller=self.controller)
        self.settings_panel = SettingsPanel(self.notebook, controller=self.controller)

        self.panels_by_id: Dict[str, wx.Panel] = {
            "SCRIPT": self.script_panel,
            "MIXER": self.mixer_panel,
            "VST_RACK": self.vst_panel,
            "SETTINGS": self.settings_panel,
        }

        self.notebook.AddPage(self.script_panel, "1. Roteiro Vivo (Alt+1)")
        self.notebook.AddPage(self.mixer_panel, "2. Mixer 4 Camadas (Alt+3)")
        self.notebook.AddPage(self.vst_panel, "3. Rack Plugins VST3 (Alt+4)")
        self.notebook.AddPage(self.settings_panel, "4. Configurações (Alt+5)")

        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_notebook_page_changed)

        main_sizer.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 2)
        self.SetSizer(main_sizer)

    def _build_statusbar(self) -> None:
        self.statusbar = self.CreateStatusBar(5)
        self.statusbar.SetStatusWidths([-3, -2, -2, -2, -2])

    def _update_title_and_statusbar(self) -> None:
        proj = self.controller.project
        sc = self.script_panel.current_scene
        ln = self.script_panel.current_line
        wd = self.script_panel.current_word
        panel_label = PANEL_LABELS.get(self.controller.active_panel, self.controller.active_panel)

        self.SetTitle(f"{proj.title} — Echosphere Studio v{APP_VERSION} (wxPython Nativo)")

        if self.statusbar:
            self.statusbar.SetStatusText(f"Projeto: {proj.title} ({sc.title if sc else 'Cena 1'})", 0)
            self.statusbar.SetStatusText(f"Painel: {panel_label}", 1)
            if ln and wd:
                self.statusbar.SetStatusText(
                    f'Cursor: {ln.speaker} | Palavra "{wd.text}" ({self.script_panel.word_idx + 1}/{len(ln.words)})',
                    2,
                )
            else:
                self.statusbar.SetStatusText("Cursor: Vazio", 2)

            pb_status = "TOCANDO" if proj.is_playing else "PAUSADO"
            pos_ms = self.controller.estimate_playhead_ms() or proj.cursor_ms
            self.statusbar.SetStatusText(f"Transporte: {pb_status} ({pos_ms / 1000.0:.2f}s)", 3)
            self.statusbar.SetStatusText(self.controller.get_queue_status_text(), 4)

    def _on_controller_state_change(self) -> None:
        if not self:
            return
        # Se `controller.set_active_panel(...)` mudou o painel (ex.: tecla E no ScriptTimelinePanel), sincroniza o Notebook
        target_panel = self.controller.active_panel
        if target_panel in PANEL_ORDER:
            target_idx = PANEL_ORDER.index(target_panel)
            if self.notebook.GetSelection() != target_idx:
                self._changing_notebook_programmatically = True
                try:
                    self.notebook.SetSelection(target_idx)
                finally:
                    self._changing_notebook_programmatically = False
                self._focus_panel_primary_control(target_panel, announce=False)

        self._last_project_fingerprint = self._compute_project_fingerprint()
        self.script_panel.sync_from_project()
        self.mixer_panel.sync_from_project()
        self.vst_panel.sync_from_project()
        self._update_title_and_statusbar()

    def _on_timer_tick(self, event: wx.TimerEvent) -> None:
        was_playing = bool(self.controller.project.is_playing)
        if self.controller.is_currently_playing():
            est = self.controller.estimate_playhead_ms()
            if est is not None:
                self.controller.playhead_ms = est
            self.script_panel.waveform.Refresh()
            self._update_title_and_statusbar()
        elif was_playing:
            self.controller._sync_speaker_context()
            self.script_panel.waveform.Refresh()
            self._update_title_and_statusbar()

        fp = self._compute_project_fingerprint()
        if fp != self._last_project_fingerprint:
            self._last_project_fingerprint = fp
            self._on_controller_state_change()

        # Auto-Save silencioso periódico quando configurado com intervalo > 0
        s = self.controller.project.settings
        if s.auto_save_enabled and s.auto_save_interval_sec > 0:
            now = time.monotonic()
            if now - self._last_autosave_ts >= float(s.auto_save_interval_sec):
                self._last_autosave_ts = now
                self.controller.sync_autosave_state()

    def _on_notebook_page_changed(self, event: wx.BookCtrlEvent) -> None:
        idx = event.GetSelection()
        if 0 <= idx < len(PANEL_ORDER):
            panel_id = PANEL_ORDER[idx]
            if not self._changing_notebook_programmatically:
                self.controller.set_active_panel(panel_id, announce_switch=True)
                self._focus_panel_primary_control(panel_id, announce=False)
        event.Skip()

    def switch_to_panel(self, panel_id: str, announce: bool = True) -> None:
        if panel_id not in PANEL_ORDER:
            return
        idx = PANEL_ORDER.index(panel_id)
        if self.controller.active_panel == panel_id and self.notebook.GetSelection() == idx:
            self._focus_panel_primary_control(panel_id, announce=announce)
            return
        self._changing_notebook_programmatically = True
        try:
            self.notebook.SetSelection(idx)
        finally:
            self._changing_notebook_programmatically = False
        self.controller.set_active_panel(panel_id, announce_switch=announce)
        self._focus_panel_primary_control(panel_id, announce=False)
        self._update_title_and_statusbar()

    def _focus_panel_primary_control(self, panel_id: str, announce: bool = False) -> None:
        if announce:
            label = PANEL_LABELS.get(panel_id, panel_id)
            self.controller.announce(f"Painel alterado para: {label}.")

        if panel_id == "SCRIPT":
            self.script_panel.focus_main_control()
        elif panel_id == "MIXER":
            self.mixer_panel.focus_main_control()
        elif panel_id == "VST_RACK":
            self.vst_panel.focus_main_control()
        elif panel_id == "SETTINGS":
            self.settings_panel.focus_main_control()

    def cycle_panel(self, direction: int) -> None:
        cur_idx = PANEL_ORDER.index(self.controller.active_panel) if self.controller.active_panel in PANEL_ORDER else 0
        next_idx = (cur_idx + direction) % len(PANEL_ORDER)
        self.switch_to_panel(PANEL_ORDER[next_idx], announce=True)

    def open_panel_dropdown(self) -> None:
        cur_idx = PANEL_ORDER.index(self.controller.active_panel) if self.controller.active_panel in PANEL_ORDER else 0
        items = [
            CycleDropdownItem(
                id=pid,
                label=PANEL_LABELS[pid],
                is_current=(pid == self.controller.active_panel),
            )
            for pid in PANEL_ORDER
        ]
        dlg = CycleDropdownDialog(
            parent=self,
            controller=self.controller,
            title="Alternar Painel do Estúdio (Ctrl+F6)",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id=self.controller.active_element_id,
            origin_control=wx.Window.FindFocus(),
            on_select=lambda it: self.switch_to_panel(it.id, announce=True),
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_command_palette(self) -> None:
        origin_ctrl = wx.Window.FindFocus()
        dlg = CommandPaletteDialog(
            parent=self,
            controller=self.controller,
            origin_element_id=self.controller.active_element_id,
            origin_control=origin_ctrl,
            on_open_voice_hub=lambda tab, q: self.script_panel.open_voice_catalog_dialog(
                initial_tab=tab, initial_query=q, initial_prompt=q
            ),
        )
        dlg.ShowModal()
        dlg.Destroy()
        self._on_controller_state_change()

    def open_new_project_dialog(self) -> None:
        dlg = NewProjectDialog(parent=self, controller=self.controller, origin_control=wx.Window.FindFocus())
        dlg.ShowModal(); dlg.Destroy()
        self._on_controller_state_change()

    def open_project_dialog(self) -> None:
        dlg = OpenProjectDialog(parent=self, controller=self.controller, origin_control=wx.Window.FindFocus())
        dlg.ShowModal(); dlg.Destroy()
        self._on_controller_state_change()

    def open_export_dialog(self) -> None:
        from ui_wx.dialogs.export_dialog import ExportProjectDialog
        dlg = ExportProjectDialog(parent=self, controller=self.controller, origin_element_id=self.controller.active_element_id, origin_control=wx.Window.FindFocus())
        dlg.ShowModal(); dlg.Destroy()
        self._on_controller_state_change()

    def export_project_backup_dialog(self) -> None:
        from pathlib import Path
        origin_ctrl = wx.Window.FindFocus()
        with wx.FileDialog(
            self,
            "Exportar Backup de Projeto (.echo.json)",
            wildcard="Projeto Echosphere (*.echo.json)|*.echo.json",
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                out = self.controller.state.project_service.export_project_to_json_file(
                    self.controller.project, Path(dlg.GetPath())
                )
                self.controller.announce(f"Backup exportado em: {out.name}.")
        schedule_safe_focus(origin_ctrl)

    def import_project_backup_dialog(self) -> None:
        origin_ctrl = wx.Window.FindFocus()
        with wx.FileDialog(
            self,
            "Importar Backup de Projeto (.echo.json)",
            wildcard="Projeto Echosphere (*.echo.json)|*.echo.json",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.controller.open_project(dlg.GetPath())
                self._on_controller_state_change()
        schedule_safe_focus(origin_ctrl)

    def open_scene_manager_dialog(self) -> None:
        origin_ctrl = wx.Window.FindFocus()
        origin_panel = self.controller.active_panel
        jumped = self.script_panel.open_scene_manager_dialog(
            origin_control=origin_ctrl,
            origin_element_id=self.controller.active_element_id,
        )
        if not jumped and origin_panel != "SCRIPT":
            self.controller.set_active_panel(origin_panel, announce_switch=False)
            schedule_safe_focus(origin_ctrl)

    def open_import_audio_dialog(self) -> None:
        ln = self.script_panel.current_line
        sc = self.script_panel.current_scene
        if not ln or not sc:
            return
        dlg = ImportAudioDialog(
            parent=self,
            controller=self.controller,
            line=ln,
            scene_id=sc.id,
            origin_control=wx.Window.FindFocus(),
        )
        dlg.ShowModal()
        dlg.Destroy()
        self._on_controller_state_change()

    def open_voice_profile_builder(self) -> None:
        ln = self.script_panel.current_line
        spk = ln.speaker if ln else "NARRADOR"
        applied_data: Dict[str, str] = {}

        def _on_profile_applied(
            _profile: Dict[str, Any],
            generated_prompt: str,
            inferred_gender: str,
            inferred_age: str,
        ) -> None:
            applied_data["prompt"] = generated_prompt
            applied_data["gender"] = inferred_gender
            applied_data["age"] = inferred_age

        dlg = VoiceProfileBuilderDialog(
            parent=self,
            controller=self.controller,
            target_speaker=spk,
            origin_control=wx.Window.FindFocus(),
            on_apply=_on_profile_applied,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self._on_controller_state_change()
        if applied_data.get("prompt"):
            self.script_panel.open_voice_catalog_dialog(
                initial_tab="DESIGN",
                initial_prompt=applied_data["prompt"],
            )

    def _open_unified_sfx_manager(self) -> None:
        self.switch_to_panel("SCRIPT", announce=False)
        self.script_panel._open_markers_dropdown()

    def open_user_manual_dialog(self, initial_query: str = "", initial_category: str = "ALL") -> None:
        from ui_wx.dialogs.user_manual_dialog import UserManualDialog
        dlg = UserManualDialog(
            parent=self, controller=self.controller, initial_query=initial_query, initial_category=initial_category,
            origin_element_id=self.controller.active_element_id, origin_control=wx.Window.FindFocus(),
        )
        dlg.ShowModal()
        dlg.Destroy()

    def announce_context_help(self) -> None:
        panel = self.controller.active_panel
        msg = PANEL_HELP.get(panel, PANEL_HELP["SCRIPT"])
        self.controller.announce(f"{msg} Pressione Shift+F1 para abrir o Manual Interativo pesquisável.")

    def announce_version_info(self) -> None:
        vinfo = get_version_info()
        msg = (
            f"{vinfo['app_name']} versão {vinfo['version']} "
            f"({vinfo['runtime_mode_label']}, compilado em {vinfo['build_date']})."
        )
        self.controller.announce(msg)

    def _is_focus_in_modal_dialog(self, focused: Optional[wx.Window], event_obj: Optional[Any] = None) -> bool:
        for candidate in (focused, event_obj if isinstance(event_obj, wx.Window) else None):
            win = candidate
            while win is not None:
                if isinstance(win, wx.Dialog):
                    return True
                win = win.GetParent()
        for top in wx.GetTopLevelWindows():
            if isinstance(top, wx.Dialog) and top.IsShown() and (top.IsModal() or top.IsActive()):
                return True
        return False

    def _is_focus_in_text_input(self, focused: Optional[wx.Window]) -> bool:
        return isinstance(focused, wx.TextCtrl)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in MODIFIER_KEYCODES:
            event.Skip()
            return

        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()
        is_repeat = is_auto_repeat(event)
        focused = wx.Window.FindFocus()
        uni = event.GetUnicodeKey()

        key_name = keycode_to_name(code, uni)
        if key_name:
            self.controller.record_key_press(
                key_name=key_name,
                code=key_name,
                ctrl=ctrl,
                alt=alt,
                shift=shift,
                is_repeat=is_repeat,
            )

        # F12 -> Caixa-Preta | Ctrl+Shift+Z -> Histórico
        if code == ord("Z") and ctrl and shift and not alt and not is_repeat and not self._is_focus_in_modal_dialog(focused, event.GetEventObject()):
            from ui_wx.studio_pro_actions import open_undo_history_dialog
            open_undo_history_dialog(self); return
        if code == wx.WXK_F12 and not ctrl and not alt and not shift:
            if not is_repeat:
                self.controller.flag_user_bug(f"Acionado via F12 no painel {self.controller.active_panel}")
            return

        if self._is_focus_in_modal_dialog(focused, event.GetEventObject()):
            event.Skip()
            return

        in_text = self._is_focus_in_text_input(focused)

        # F1 -> Ajuda Contextual Falada | Shift+F1 -> Manual Interativo Pesquisável
        if code == wx.WXK_F1 and not alt and not ctrl:
            self.open_user_manual_dialog() if shift else self.announce_context_help()
            return

        # Ctrl+Shift+D -> Alternar Modo Debug
        if code == ord("D") and ctrl and shift and not alt:
            if not is_repeat:
                self.controller.toggle_telemetry()
            return

        if alt and not ctrl and not shift and code == ord("M"):
            if not is_repeat:
                self.script_panel.open_publication_metadata_dialog()
            return

        # Alt+1..5 -> Navegação direta entre os painéis (Alt+2 abre o Gerenciador Unificado de Efeitos da Cena)
        if alt and not ctrl and not shift and ord("1") <= code <= ord("5"):
            panel_hotkey_map = {
                ord("1"): "SCRIPT",
                ord("3"): "MIXER",
                ord("4"): "VST_RACK",
                ord("5"): "SETTINGS",
            }
            if code == ord("2"):
                self._open_unified_sfx_manager()
                return
            target_pid = panel_hotkey_map.get(code)
            if target_pid:
                self.switch_to_panel(target_pid, announce=True)
            return

        # F6 / Shift+F6 / Ctrl+F6 -> Ciclagem e Dropdown de Painéis
        if code == wx.WXK_F6 and not alt:
            if ctrl:
                self.open_panel_dropdown()
            else:
                self.cycle_panel(-1 if shift else 1)
            return

        if not in_text:
            if code == wx.WXK_F9 and not ctrl and not alt and not shift and not is_repeat:
                from ui_wx.studio_pro_actions import open_preflight_dialog
                open_preflight_dialog(self); return

            if ctrl and not alt and not shift:
                ctrl_map = {
                    ord("Z"): self.controller.undo, ord("Y"): self.controller.redo, ord("S"): self.controller.save_project,
                    ord("N"): self.open_new_project_dialog, ord("O"): self.open_project_dialog,
                    ord("E"): self.open_export_dialog, ord("P"): self.open_voice_profile_builder,
                }
                if code in ctrl_map:
                    ctrl_map[code](); return

            if (code in (ord("/"), wx.WXK_DIVIDE) or uni == ord("/")) and not ctrl and not alt and not shift:
                self.open_command_palette(); return

            if code == wx.WXK_F10 and not ctrl and not alt:
                event.Skip(); return

            # No Roteiro Vivo (`SCRIPT`), roteia Tab/Space e teclas fora de menus sem roubar foco da MenuBar (`Alt`).
            if self.controller.active_panel == "SCRIPT":
                is_script_alt = alt and (
                    code in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT)
                    or (32 <= code <= 126 and chr(code).lower() in ("e", "l", "v", "c"))
                )
                if alt and not is_script_alt:
                    event.Skip(); return
                if code in (wx.WXK_SPACE, wx.WXK_TAB) or focused != self.script_panel.list_ctrl:
                    if not alt and self.script_panel.list_ctrl and focused in (self, self.notebook, self.script_panel):
                        safe_focus(self.script_panel.list_ctrl)
                    if self.script_panel.handle_key_event(key_code=code, unicode_key=uni, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat):
                        return

            if self.controller.active_panel == "SETTINGS":
                if isinstance(focused, (wx.Button, wx.CheckBox, wx.Choice, wx.TextCtrl)) and code != wx.WXK_ESCAPE:
                    event.Skip(); return
                if code == wx.WXK_TAB and not ctrl and not alt and focused == self.settings_panel.list_ctrl:
                    event.Skip(); return
                if not alt and self.settings_panel.list_ctrl and focused in (self, self.notebook, self.settings_panel):
                    safe_focus(self.settings_panel.list_ctrl)
                if self.settings_panel.handle_key_event(key_code=code, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat):
                    return

            # Transporte global (`Space` / `Ctrl+Space`) em MIXER/VST_RACK, sem capturar sobre botões/caixas internas.
            if code == wx.WXK_SPACE and not alt and self.controller.active_panel not in ("SCRIPT", "SETTINGS") and not isinstance(focused, (wx.Button, wx.CheckBox, wx.Choice, wx.TextCtrl)):
                self.script_panel.trigger_contextual_space_playback(loop=shift, ctrl=ctrl); return

        event.Skip()

    def _on_close(self, event: wx.CloseEvent) -> None:
        try:
            if self.timer.IsRunning():
                self.timer.Stop()
        except Exception as exc:
            _LOGGER.debug("Erro ao parar timer no fechamento: %s", exc)
        try:
            self.controller.state.close()
        except Exception as exc:
            _LOGGER.debug("Erro ao fechar AppState: %s", exc)
        event.Skip()
