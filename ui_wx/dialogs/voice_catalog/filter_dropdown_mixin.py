# Role: controller
"""Mixin de filtros rápidos, limpeza, ordenação e dropdowns do Catálogo de Vozes."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional
import wx

from backend.services.voice_catalog_policy import (
    AGE_FILTERS,
    CATEGORY_FILTERS,
    COMMUNITY_CATEGORY_FILTERS,
    COMMUNITY_VOICE_SORT_OPTIONS,
    GENDER_FILTERS,
    LANGUAGE_FILTERS,
    MY_VOICE_SORT_OPTIONS,
)
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.dialogs.voice_catalog.catalog_defaults import DESIGN_AGE_OPTIONS, DESIGN_GENDER_OPTIONS
from ui_wx.dialogs.voice_catalog.facade_bridge import get_cycle_dropdown_dialog_cls
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog


class FilterDropdownMixin:
    """Filtros rápidos (F2), limpeza (F3), ordenação (F8) e dropdowns Ctrl+Tecla."""

    def open_quick_filter_dialog(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            self._open_my_quick_filter()
        elif tab == "COMMUNITY":
            self._open_comm_quick_filter()

    def _open_my_quick_filter(self) -> None:
        def _on_my_filters(g_idx: int, a_idx: int, l_idx: int, c_idx: int, s_idx: int = 0) -> None:
            self.my_gender_idx, self.my_age_idx, self.my_lang_idx, self.my_cat_idx = g_idx, a_idx, l_idx, c_idx
            self.my_sort_idx = max(0, min(len(MY_VOICE_SORT_OPTIONS) - 1, s_idx))
            self.my_gender_choice.SetSelection(g_idx)
            self.my_age_choice.SetSelection(a_idx)
            self.my_cat_choice.SetSelection(c_idx)
            self.my_sort_choice.SetSelection(self.my_sort_idx)
            self._focus_my_list()
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
            self.controller.record_client_action(
                "VOICE_FILTERS_APPLIED",
                f"Filtros rápidos aplicados em Minhas Vozes ({len(self.my_voices)} vozes)",
                {"tab": "MY_VOICES", "gender": GENDER_FILTERS[g_idx]["id"], "age": AGE_FILTERS[a_idx]["id"], "language": LANGUAGE_FILTERS[l_idx]["id"], "category": CATEGORY_FILTERS[c_idx]["id"], "sort_by": MY_VOICE_SORT_OPTIONS[self.my_sort_idx]["id"], "results_count": len(self.my_voices)},
            )

        dlg = VoiceFilterDialog(self, controller=self.controller, tab_code="MY_VOICES", gender_idx=self.my_gender_idx, age_idx=self.my_age_idx, lang_idx=self.my_lang_idx, cat_idx=self.my_cat_idx, sort_idx=self.my_sort_idx, default_lang_idx=1, origin_control=self.my_list_ctrl, on_apply=_on_my_filters)
        dlg.ShowModal()
        dlg.Destroy()

    def _open_comm_quick_filter(self) -> None:
        def _on_comm_filters(g_idx: int, a_idx: int, l_idx: int, c_idx: int, s_idx: int = 0) -> None:
            if self._comm_debounce_timer.IsRunning():
                self._comm_debounce_timer.Stop()
            self.comm_gender_idx, self.comm_age_idx, self.comm_lang_idx, self.comm_cat_idx = g_idx, a_idx, l_idx, c_idx
            self.comm_sort_idx = max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, s_idx))
            self.comm_gender_choice.SetSelection(g_idx)
            self.comm_age_choice.SetSelection(a_idx)
            self.comm_lang_choice.SetSelection(l_idx)
            self.comm_cat_choice.SetSelection(c_idx)
            self.comm_sort_choice.SetSelection(self.comm_sort_idx)
            self._focus_comm_list()
            self._search_comm_voices(announce_res=True)
            self.controller.record_client_action(
                "VOICE_FILTERS_APPLIED",
                f"Filtros rápidos aplicados na Comunidade ({len(self.comm_voices)} vozes)",
                {"tab": "COMMUNITY", "gender": GENDER_FILTERS[g_idx]["id"], "age": AGE_FILTERS[a_idx]["id"], "language": LANGUAGE_FILTERS[l_idx]["id"], "category": COMMUNITY_CATEGORY_FILTERS[c_idx]["id"], "sort_by": COMMUNITY_VOICE_SORT_OPTIONS[self.comm_sort_idx]["id"], "results_count": len(self.comm_voices)},
            )

        dlg = VoiceFilterDialog(self, controller=self.controller, tab_code="COMMUNITY", gender_idx=self.comm_gender_idx, age_idx=self.comm_age_idx, lang_idx=self.comm_lang_idx, cat_idx=self.comm_cat_idx, sort_idx=self.comm_sort_idx, default_lang_idx=0, origin_control=self.comm_list_ctrl, on_apply=_on_comm_filters)
        dlg.ShowModal()
        dlg.Destroy()

    def reset_active_tab_filters(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            self.my_gender_idx, self.my_age_idx, self.my_lang_idx, self.my_cat_idx, self.my_sort_idx = 0, 0, 1, 0, 0
            for ch in (self.my_gender_choice, self.my_age_choice, self.my_cat_choice, self.my_sort_choice):
                ch.SetSelection(0)
            self._suppress_search_text_event = True
            try:
                self.my_search_input.ChangeValue("")
            finally:
                self._suppress_search_text_event = False
            self._search_my_voices("", announce_res=False, preserve_current_voice=True)
            first_msg = f" {self._format_my_voice_lean(self.my_selected_idx)}" if self.my_voices else ""
            self.controller.record_client_action("VOICE_FILTERS_RESET", f"Filtros limpos em Minhas Vozes ({len(self.my_voices)} vozes)", {"tab": "MY_VOICES", "count": len(self.my_voices)})
            self.controller.announce(f"Filtros limpos. {len(self.my_voices)} vozes disponíveis.{first_msg}")
        elif tab == "COMMUNITY":
            self.comm_gender_idx = self.comm_age_idx = self.comm_lang_idx = self.comm_cat_idx = self.comm_sort_idx = 0
            for ch in (self.comm_gender_choice, self.comm_age_choice, self.comm_lang_choice, self.comm_cat_choice, self.comm_sort_choice):
                ch.SetSelection(0)
            self._suppress_search_text_event = True
            try:
                self.comm_search_input.ChangeValue("")
            finally:
                self._suppress_search_text_event = False
            self._search_comm_voices(announce_res=False)
            first_msg = f" {self._format_comm_voice_lean(self.comm_selected_idx)}" if self.comm_voices else ""
            self.controller.record_client_action("VOICE_FILTERS_RESET", f"Filtros limpos na Comunidade ({len(self.comm_voices)} vozes)", {"tab": "COMMUNITY", "count": len(self.comm_voices)})
            self.controller.announce(f"Filtros limpos (Português Brasil). {len(self.comm_voices)} vozes disponíveis.{first_msg}")

    def cycle_active_tab_sort(self, step: int = 1) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            self.my_sort_idx = (self.my_sort_idx + step + len(MY_VOICE_SORT_OPTIONS)) % len(MY_VOICE_SORT_OPTIONS)
            self.my_sort_choice.SetSelection(self.my_sort_idx)
            opt = MY_VOICE_SORT_OPTIONS[self.my_sort_idx]
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            first_msg = f" {self._format_my_voice_lean(self.my_selected_idx)}" if self.my_voices else ""
            self.controller.record_client_action("VOICE_SORT_CHANGED", f"Ordenação em Minhas Vozes: {opt['label']}", {"tab": "MY_VOICES", "sort_by": opt["id"], "count": len(self.my_voices)})
            self.controller.announce(f"Ordenação: {opt['label']}.{first_msg}")
        elif tab == "COMMUNITY":
            self.comm_sort_idx = (self.comm_sort_idx + step + len(COMMUNITY_VOICE_SORT_OPTIONS)) % len(COMMUNITY_VOICE_SORT_OPTIONS)
            self.comm_sort_choice.SetSelection(self.comm_sort_idx)
            opt = COMMUNITY_VOICE_SORT_OPTIONS[self.comm_sort_idx]
            self._search_comm_voices(announce_res=False)
            first_msg = f" {self._format_comm_voice_lean(self.comm_selected_idx)}" if self.comm_voices else ""
            self.controller.record_client_action("VOICE_SORT_CHANGED", f"Ordenação na Comunidade: {opt['label']}", {"tab": "COMMUNITY", "sort_by": opt["id"], "count": len(self.comm_voices)})
            self.controller.announce(f"Ordenação na Comunidade: {opt['label']}.{first_msg}")

    def open_sort_dropdown(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            def _apply(i: int) -> None:
                self.my_sort_idx = i
                self.my_sort_choice.SetSelection(i)
                self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
            self._open_cycle_filter_dropdown("Ordenar Minhas Vozes Salvas", MY_VOICE_SORT_OPTIONS, self.my_sort_idx, "voice-catalog-list", self.my_list_ctrl, _apply)
        elif tab == "COMMUNITY":
            def _apply(i: int) -> None:
                self.comm_sort_idx = i
                self.comm_sort_choice.SetSelection(i)
                self._search_comm_voices(announce_res=True)
            self._open_cycle_filter_dropdown("Ordenar Biblioteca da Comunidade", COMMUNITY_VOICE_SORT_OPTIONS, self.comm_sort_idx, "community-voice-list", self.comm_list_ctrl, _apply)

    def _open_cycle_filter_dropdown(
        self, title: str, options: List[Dict[str, str]], current_idx: int,
        origin_element_id: str, origin_control: Optional[wx.Window], on_pick_idx: Callable[[int], None],
    ) -> None:
        items = [CycleDropdownItem(id=opt["id"], label=opt["label"], is_current=(i == current_idx)) for i, opt in enumerate(options)]

        def _on_sel(it: CycleDropdownItem) -> None:
            idx = next((i for i, opt in enumerate(options) if opt["id"] == it.id), None)
            if idx is not None:
                on_pick_idx(idx)

        dropdown_cls = get_cycle_dropdown_dialog_cls()
        dlg = dropdown_cls(self, controller=self.controller, title=title, items=items, initial_selected_idx=current_idx, origin_element_id=origin_element_id, origin_control=origin_control, on_select=_on_sel)
        dlg.ShowModal()
        dlg.Destroy()

    def _open_gender_dropdown_my(self) -> None:
        def _apply(i: int) -> None:
            self.my_gender_idx = i; self.my_gender_choice.SetSelection(i)
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Gênero de Vozes", GENDER_FILTERS, self.my_gender_idx, "voice-catalog-search-input", self.my_search_input, _apply)

    def _open_cat_dropdown_my(self) -> None:
        def _apply(i: int) -> None:
            self.my_cat_idx = i; self.my_cat_choice.SetSelection(i)
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Categoria de Vozes", CATEGORY_FILTERS, self.my_cat_idx, "voice-catalog-search-input", self.my_search_input, _apply)

    def _open_gender_dropdown_comm(self) -> None:
        def _apply(i: int) -> None:
            self.comm_gender_idx = i; self.comm_gender_choice.SetSelection(i)
            self._search_comm_voices(announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Gênero — Comunidade", GENDER_FILTERS, self.comm_gender_idx, "community-voice-search-input", self.comm_search_input, _apply)

    def _open_cat_dropdown_comm(self) -> None:
        def _apply(i: int) -> None:
            self.comm_cat_idx = i; self.comm_cat_choice.SetSelection(i)
            self._search_comm_voices(announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Estilo — Comunidade", COMMUNITY_CATEGORY_FILTERS, self.comm_cat_idx, "community-voice-search-input", self.comm_search_input, _apply)

    def _open_gender_dropdown_design(self) -> None:
        def _apply(i: int) -> None:
            self.design_gender_idx = i; self.design_gender_choice.SetSelection(i)
            self.controller.announce(f"Gênero: {DESIGN_GENDER_OPTIONS[i]['label']}.")
        self._open_cycle_filter_dropdown("Gênero no Voice Design", DESIGN_GENDER_OPTIONS, self.design_gender_idx, "voice-design-prompt-input", wx.Window.FindFocus() or self.design_gender_choice, _apply)

    def _open_age_dropdown_design(self) -> None:
        def _apply(i: int) -> None:
            self.design_age_idx = i; self.design_age_choice.SetSelection(i)
            self.controller.announce(f"Idade: {DESIGN_AGE_OPTIONS[i]['label']}.")
        self._open_cycle_filter_dropdown("Idade no Voice Design", DESIGN_AGE_OPTIONS, self.design_age_idx, "voice-design-prompt-input", wx.Window.FindFocus() or self.design_age_choice, _apply)
