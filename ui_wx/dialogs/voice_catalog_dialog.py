# Role: controller
"""Diálogo Nativo do Catálogo de Vozes, Biblioteca da Comunidade e Voice Design."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import wx

from backend.services.voice_catalog_policy import LANGUAGE_FILTERS
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog
from ui_wx.dialogs.voice_catalog.catalog_defaults import (
    DEFAULT_COMMUNITY_VOICES,
    DEFAULT_DESIGN_SAMPLE_TEXT,
    DESIGN_AGE_OPTIONS,
    DESIGN_GENDER_OPTIONS,
)
from ui_wx.dialogs.voice_catalog.community_input_mixin import CommunityInputMixin
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin
from ui_wx.dialogs.voice_catalog.design_tab_builder import build_design_tab
from ui_wx.dialogs.voice_catalog.design_tab_mixin import DesignTabMixin
from ui_wx.dialogs.voice_catalog.filter_dropdown_mixin import FilterDropdownMixin
from ui_wx.dialogs.voice_catalog.global_shortcuts import handle_catalog_char_hook
from ui_wx.dialogs.voice_catalog.my_voices_input_mixin import MyVoicesInputMixin
from ui_wx.dialogs.voice_catalog.my_voices_mixin import MyVoicesMixin
from ui_wx.dialogs.voice_catalog.post_assign_mixin import PostAssignMixin
from ui_wx.dialogs.voice_catalog.tab_builders import build_community_tab, build_my_voices_tab
from ui_wx.dialogs.voice_catalog.voice_label_policy import (
    _format_age_pt,
    _format_gender_pt,
    _format_origin_short_pt,
    ensure_min_design_sample_length,
)
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog
from ui_wx.focus_guard import is_auto_repeat, is_window_alive, safe_focus, schedule_safe_focus

__all__ = [
    "VoiceCatalogDialog", "VoiceFilterDialog", "VoiceProfileBuilderDialog", "VoiceChangeRegenDialog",
    "DESIGN_GENDER_OPTIONS", "DESIGN_AGE_OPTIONS", "DEFAULT_COMMUNITY_VOICES", "DEFAULT_DESIGN_SAMPLE_TEXT",
    "ensure_min_design_sample_length", "_format_gender_pt", "_format_age_pt", "_format_origin_short_pt",
    "schedule_safe_focus", "is_auto_repeat", "CycleDropdownDialog",
]


class VoiceCatalogDialog(
    FilterDropdownMixin, PostAssignMixin, MyVoicesMixin, MyVoicesInputMixin,
    CommunitySearchMixin, CommunityPagingMixin, CommunityListMixin, CommunityInputMixin,
    DesignTabMixin, wx.Dialog,
):
    """Explorador Completo de Vozes (Minhas Vozes, Comunidade e Voice Design) a Custo Zero."""

    def __init__(
        self, parent: wx.Window, controller: StudioController, target_speaker: str = "NARRADOR",
        target_line_id: Optional[str] = None, initial_tab: str = "MY_VOICES",
        initial_query: str = "", initial_prompt: str = "", sample_text: str = "",
        origin_element_id: str = "script-timeline-focus-zone", origin_control: Optional[wx.Window] = None,
        origin_panel: Optional[str] = None,
    ) -> None:
        super().__init__(parent, title=f"Catálogo de Vozes & Voice Design — Escalando para {target_speaker}", size=(940, 640), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.target_speaker = (target_speaker or "NARRADOR").strip().upper()
        self.target_line_id = target_line_id or self.controller.project.selected_line_id
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.origin_panel: str = origin_panel or getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self._closed_handled = self._suppress_search_text_event = self._comm_live_fetched_once = False

        cast = self.controller.project.voice_cast.get(self.target_speaker)
        self.current_voice_id = getattr(cast, "voice_id", "") if cast else ""

        self.my_voices: List[Dict[str, Any]] = list(self.controller.voice_catalog_items)
        self.my_gender_idx = self.my_age_idx = self.my_cat_idx = self.my_sort_idx = self.my_selected_idx = 0
        self.my_lang_idx: int = 1

        self.comm_voices: List[Dict[str, Any]] = list(DEFAULT_COMMUNITY_VOICES)
        self.comm_gender_idx = self.comm_age_idx = self.comm_lang_idx = self.comm_cat_idx = self.comm_sort_idx = 0
        self.comm_selected_idx = self.comm_page = 0
        self.comm_page_size: int = 30
        self.comm_has_more = self._comm_loading_more = self._comm_searching_async = False
        self.comm_total_count: int = len(self.comm_voices)

        self.design_gender_idx = self.design_age_idx = self.design_selected_take_idx = 0
        self.design_takes: List[Dict[str, Any]] = []

        self._comm_debounce_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_comm_debounce_timer, self._comm_debounce_timer)

        self._build_ui(initial_query, initial_prompt, sample_text)
        self._search_my_voices(initial_query, announce_res=False, preserve_current_voice=not bool(initial_query))
        self._populate_comm_list()
        self._update_comm_pagination_ui()

        self.notebook.ChangeSelection({"MY_VOICES": 0, "COMMUNITY": 1, "DESIGN": 2}.get(initial_tab, 0))
        if initial_tab == "COMMUNITY":
            self._comm_live_fetched_once = True
            self._search_comm_voices(announce_res=False)
        self._announce_tab_entry(initial_tab)
        self._schedule_tab_focus(initial_tab)

    def _build_ui(self, initial_query: str, initial_prompt: str, sample_text: str) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)
        lbl_top = wx.StaticText(
            self,
            label=(
                f"Personagem Alvo: {self.target_speaker} | "
                "Alt+1=Minhas Vozes, Alt+2=Comunidade, Alt+3=Voice Design | "
                "F2=Filtros/Ordenação | F3=Limpar | F7/Alt+F=Favoritar/Remover | F8/Alt+O=Ordenar | Espaço=Ouvir | H=Descrição | Enter=Escalar"
            ),
        )
        root_sizer.Add(lbl_top, 0, wx.ALL | wx.EXPAND, 8)

        self.notebook = wx.Notebook(self, name="Abas do Catálogo de Vozes")
        self.notebook.AddPage(build_my_voices_tab(self, self.notebook, initial_query), "1. Minhas Vozes Salvas (Alt+1)")
        self.notebook.AddPage(build_community_tab(self, self.notebook, initial_query), "2. Biblioteca da Comunidade (Alt+2)")
        self.notebook.AddPage(build_design_tab(self, self.notebook, initial_prompt, sample_text), "3. Criar Voz — Voice Design (Alt+3)")
        root_sizer.Add(self.notebook, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        footer_row = wx.BoxSizer(wx.HORIZONTAL)
        footer_row.AddStretchSpacer(1)
        btn_close = wx.Button(self, wx.ID_ANY, label="&Fechar Catálogo (Escape)")
        footer_row.Add(btn_close, 0)
        root_sizer.Add(footer_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.SetSizer(root_sizer)
        self.CentreOnParent()
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_tab_changed)
        btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _active_tab_code(self) -> str:
        sel = self.notebook.GetSelection()
        return ["MY_VOICES", "COMMUNITY", "DESIGN"][sel if 0 <= sel <= 2 else 0]

    def _announce_tab_entry(self, tab_code: str) -> None:
        if tab_code == "MY_VOICES":
            self.controller.record_focus_change("voice-catalog-search-input", "SCRIPT")
            self.controller.announce(
                f"Catálogo de Vozes aberto para {self.target_speaker} ({len(self.my_voices)} vozes). "
                "Digite em português ou inglês para buscar, F2 abre o Menu de Filtros Rápidos, F3 limpa filtros, "
                "Setas Cima/Baixo navegam na lista, Espaço ouve amostra, H lê a descrição completa e Enter escala a voz."
            )
        elif tab_code == "COMMUNITY":
            self.controller.record_focus_change("community-voice-search-input", "SCRIPT")
            lang_lbl = LANGUAGE_FILTERS[self.comm_lang_idx]["label"]
            count_note = f"{len(self.comm_voices)} vozes carregadas, há mais páginas (desça além da última voz ou pressione F6 / Alt+PageDown para carregar mais 30)" if self.comm_has_more else f"{len(self.comm_voices)} vozes carregadas"
            self.controller.announce(
                f"Aba 2: Biblioteca da Comunidade ativada (Idioma: {lang_lbl}, {count_note}). "
                "Digite para buscar, F2 abre o Menu de Filtros Rápidos, F3 limpa filtros, "
                "Setas Cima/Baixo navegam na lista, F6 ou Alt+PageDown carrega mais 30 vozes, "
                "Espaço ouve amostra, H lê descrição completa e Enter escala."
            )
        elif tab_code == "DESIGN":
            self.controller.record_focus_change("voice-design-prompt-input", "VOICE_DESIGN")
            self.controller.announce(
                "Aba 3: Criar Voz por Prompt (Voice Design) ativada. "
                "Digite uma descrição para a voz desejada (ou pressione Ctrl+P para abrir o Construtor de Perfil de Voz) "
                "e pressione Enter para gerar 3 takes de amostra."
            )

    def _tab_primary_control(self, tab_code: str) -> Optional[wx.Window]:
        return {"MY_VOICES": getattr(self, "my_search_input", None), "COMMUNITY": getattr(self, "comm_search_input", None), "DESIGN": getattr(self, "design_prompt_input", None)}.get(tab_code)

    def _schedule_tab_focus(self, tab_code: str) -> None:
        if is_window_alive(self):
            schedule_safe_focus(self._tab_primary_control(tab_code), delay_ms=30)

    def _focus_active_tab(self, tab_code: str) -> None:
        if is_window_alive(self):
            safe_focus(self._tab_primary_control(tab_code))

    def _on_tab_changed(self, event: wx.BookCtrlEvent) -> None:
        code = self._active_tab_code()
        if code == "COMMUNITY" and not self._comm_live_fetched_once:
            self._comm_live_fetched_once = True
            self._trigger_comm_search_async(announce_res=True) if self.IsShown() else self._search_comm_voices(announce_res=False)
        self._announce_tab_entry(code)
        self._schedule_tab_focus(code)
        event.Skip()

    def _focus_my_list(self) -> None:
        if is_window_alive(self) and is_window_alive(self.my_list_ctrl) and self.FindFocus() != self.my_list_ctrl:
            safe_focus(self.my_list_ctrl)
            self.controller.record_focus_change("voice-catalog-list", "VOICE_EXPLORER")

    def _focus_comm_list(self) -> None:
        if is_window_alive(self) and is_window_alive(self.comm_list_ctrl) and self.FindFocus() != self.comm_list_ctrl:
            safe_focus(self.comm_list_ctrl)
            self.controller.record_focus_change("community-voice-list", "COMMUNITY_VOICES")

    def _focus_search_input_for_active_tab(self, initial_text: Optional[str] = None, announce: bool = True) -> None:
        tab = self._active_tab_code()
        ctrl_input = self.my_search_input if tab == "MY_VOICES" else self.comm_search_input
        focus_id = "voice-catalog-search-input" if tab == "MY_VOICES" else "community-voice-search-input"
        safe_focus(ctrl_input)
        self.controller.record_focus_change(focus_id, "VOICE_EXPLORER")
        if initial_text is not None:
            ctrl_input.SetValue(initial_text)
            ctrl_input.SetInsertionPointEnd()
        else:
            ctrl_input.SelectAll()
            if announce:
                self.controller.announce("Campo de busca de vozes focado. Digite o termo em português ou inglês.")

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        handle_catalog_char_hook(self, event)

    def _finalize_close(self, silent: bool = False) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        if self._comm_debounce_timer.IsRunning():
            self._comm_debounce_timer.Stop()
        self.controller.record_focus_change(self.origin_element_id, self.origin_panel)
        schedule_safe_focus(self.origin_control)
        if not silent:
            self.controller.announce("Catálogo de vozes fechado. De volta ao Roteiro Vivo.")

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close(silent=False)
        event.Skip()

    def _close_dialog(self, silent: bool = False) -> None:
        self._finalize_close(silent=silent)
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
