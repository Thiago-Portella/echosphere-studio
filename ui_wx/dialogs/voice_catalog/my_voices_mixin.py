# Role: controller
"""Mixin de listagem, pesquisa, pré-escuta e escalação da aba Minhas Vozes."""

from __future__ import annotations

import logging
import wx

import backend.main as bm
from backend.services.voice_catalog_policy import (
    AGE_FILTERS,
    CATEGORY_FILTERS,
    GENDER_FILTERS,
    LANGUAGE_FILTERS,
    MY_VOICE_SORT_OPTIONS,
)
from ui_wx.dialogs.voice_catalog.voice_label_policy import (
    _format_age_pt,
    _format_gender_pt,
    _format_origin_short_pt,
)

_LOGGER = logging.getLogger(__name__)


class MyVoicesMixin:
    """Pesquisa, preenchimento de lista, detalhes e escalação na aba Minhas Vozes."""

    def _on_my_search_text(self, _event: wx.CommandEvent) -> None:
        if self._suppress_search_text_event:
            return
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _search_my_voices(
        self,
        query: str,
        refresh: bool = False,
        announce_res: bool = False,
        preserve_current_voice: bool = False,
    ) -> None:
        g_id = GENDER_FILTERS[self.my_gender_idx]["id"]
        a_id = AGE_FILTERS[self.my_age_idx]["id"]
        l_id = LANGUAGE_FILTERS[self.my_lang_idx]["id"]
        c_id = CATEGORY_FILTERS[self.my_cat_idx]["id"]
        s_id = MY_VOICE_SORT_OPTIONS[max(0, min(len(MY_VOICE_SORT_OPTIONS) - 1, self.my_sort_idx))]["id"]
        try:
            res = bm.search_elevenlabs_voices(
                q=query,
                gender=g_id,
                category=c_id,
                age=a_id,
                language=l_id,
                sort_by=s_id,
                refresh=refresh,
                active_panel="VOICE_EXPLORER",
            )
        except TypeError:
            try:
                res = bm.state.elevenlabs.search_voice_catalog(
                    bm.state.project,
                    query=query,
                    gender=g_id,
                    category=c_id,
                    language=l_id,
                    sort_by=s_id,
                    force_refresh=refresh,
                    active_panel="VOICE_EXPLORER",
                )
            except Exception as exc:
                _LOGGER.debug("Fallback de busca local de vozes falhou: %s", exc)
                res = {"items": []}
        self.my_voices = res.get("items", [])
        self.controller.voice_catalog_items = self.my_voices
        if preserve_current_voice and self.current_voice_id and self.my_voices and s_id != "recent":
            self.my_selected_idx = next(
                (i for i, v in enumerate(self.my_voices) if v.get("voice_id") == self.current_voice_id),
                0,
            )
        else:
            self.my_selected_idx = 0
        self._populate_my_list()
        if announce_res:
            if self.my_voices:
                self.controller.announce(
                    f"{len(self.my_voices)} vozes encontradas. {self._format_my_voice_lean(self.my_selected_idx)}"
                )
            else:
                self.controller.announce(
                    "Nenhuma voz encontrada para este filtro. Pressione F3 para limpar os filtros ou digite outro termo."
                )

    def _populate_my_list(self) -> None:
        self.my_list_ctrl.Freeze()
        try:
            same_count = self.my_list_ctrl.GetItemCount() == len(self.my_voices)
            if not same_count:
                self.my_list_ctrl.DeleteAllItems()
            for idx, v in enumerate(self.my_voices):
                is_cur = " [Atual]" if v.get("voice_id") == self.current_voice_id else ""
                is_fav = " ★" if v.get("is_favorited") else ""
                row = idx if same_count else self.my_list_ctrl.InsertItem(idx, str(idx + 1))
                if same_count:
                    self.my_list_ctrl.SetItem(row, 0, str(idx + 1))
                self.my_list_ctrl.SetItem(row, 1, f"{v.get('voice_name', '')}{is_fav}{is_cur}")
                self.my_list_ctrl.SetItem(row, 2, f"{_format_gender_pt(v.get('gender', ''))} / {_format_age_pt(v.get('age', ''))}")
                self.my_list_ctrl.SetItem(row, 3, f"{_format_origin_short_pt(v.get('category', ''))} ({v.get('use_case', 'Diálogo')})")
                self.my_list_ctrl.SetItem(row, 4, str(v.get("description", ""))[:130])
            if self.my_voices:
                self._select_my_row(self.my_selected_idx)
        finally:
            self.my_list_ctrl.Thaw()

    def _select_my_row(self, idx: int) -> None:
        if not self.my_voices:
            return
        target = max(0, min(len(self.my_voices) - 1, idx))
        prev = self.my_selected_idx
        self.my_selected_idx = target
        count = self.my_list_ctrl.GetItemCount()
        if 0 <= prev < count and prev != target:
            self.my_list_ctrl.SetItemState(prev, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
        if 0 <= target < count:
            self.my_list_ctrl.SetItemState(
                target,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
            )
            self.my_list_ctrl.EnsureVisible(target)

    def _format_my_voice_lean(self, idx: int) -> str:
        if not (0 <= idx < len(self.my_voices)):
            return "Nenhuma voz encontrada para este filtro."
        v = self.my_voices[idx]
        raw_name = str(v.get("voice_name", ""))
        short_name = raw_name.split("(")[0].split("[")[0].strip() or raw_name
        is_cur = " [Voz atual]" if v.get("voice_id") == self.current_voice_id else ""
        is_fav = " [Favorita]" if v.get("is_favorited") else ""
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        origin_pt = _format_origin_short_pt(str(v.get("category", "")))
        return f"{short_name}{is_fav}{is_cur} ({gender_pt}, {age_pt}, {origin_pt}) — {idx + 1} de {len(self.my_voices)}"

    def _announce_my_voice(self, idx: int) -> None:
        if not (0 <= idx < len(self.my_voices)):
            self.controller.announce(
                "Nenhuma voz encontrada para este filtro. Pressione F3 para limpar os filtros ou digite outro termo."
            )
            return
        self.controller.announce(self._format_my_voice_lean(idx))

    def _announce_my_voice_details(self, idx: int) -> None:
        if not (0 <= idx < len(self.my_voices)):
            self.controller.announce("Nenhuma voz selecionada para ler detalhes.")
            return
        v = self.my_voices[idx]
        desc = str(v.get("description") or "Sem descrição cadastrada.").strip()
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        origin_pt = _format_origin_short_pt(str(v.get("category", "")))
        accent = str(v.get("accent") or "Padrão")
        use_case = str(v.get("use_case") or "Diálogo")
        msg = (
            f"Detalhes da voz {v.get('voice_name')}: "
            f"Gênero: {gender_pt}. Idade: {age_pt}. Origem: {origin_pt}. "
            f"Sotaque: {accent}. Uso: {use_case}. Descrição completa: {desc}"
        )
        self.controller.record_client_action(
            "VOICE_DETAILS_READ",
            f"Descrição completa lida: {v.get('voice_name')}",
            {"voice_id": v.get("voice_id"), "voice_name": v.get("voice_name"), "tab": "MY_VOICES"},
        )
        self.controller.announce(msg)

    def _on_my_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.my_gender_idx = max(0, self.my_gender_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_age_choice(self, _event: wx.CommandEvent) -> None:
        self.my_age_idx = max(0, self.my_age_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_cat_choice(self, _event: wx.CommandEvent) -> None:
        self.my_cat_idx = max(0, self.my_cat_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_sort_choice(self, _event: wx.CommandEvent) -> None:
        self.my_sort_idx = max(0, self.my_sort_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _preview_my_voice(self) -> None:
        if not self.my_voices:
            self.controller.announce("Nenhuma voz na lista para ouvir amostra.")
            return
        v = self.my_voices[self.my_selected_idx]
        self.controller.silence_announcer()
        bm.preview_elevenlabs_voice(
            bm.ElevenLabsVoicePreviewRequest(voice_id=str(v.get("voice_id")), active_panel="VOICE_EXPLORER")
        )

    def _assign_my_voice(self, synthesize_now: bool = False) -> None:
        if not self.my_voices:
            return
        v = self.my_voices[self.my_selected_idx]
        vid, vname = str(v.get("voice_id", "")), str(v.get("voice_name", ""))
        res = bm.update_elevenlabs_cast(
            bm.ElevenLabsCastUpdateRequest(speaker=self.target_speaker, voice_id=vid, active_panel="VOICE_EXPLORER")
        )
        spoken_res = res.get("spoken")
        if not res.get("ok", True):
            self.controller.announce(spoken_res or "Falha ao escalar voz.")
            return
        prompted = self._maybe_prompt_post_voice_change(vname, synthesize_now=synthesize_now)
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res and not prompted:
            self.controller.announce(spoken_res)

    def _append_my_voice_layer(self) -> None:
        if not self.my_voices:
            return
        if not self.target_line_id:
            self.controller.announce("Nenhuma fala selecionada para anexar camada de voz.")
            return
        v = self.my_voices[self.my_selected_idx]
        res = bm.api_append_voice_layer(
            bm.ElevenLabsAppendLayerRequest(
                line_id=self.target_line_id,
                voice_id=str(v.get("voice_id")),
                voice_name=str(v.get("voice_name")),
                active_panel="VOICE_EXPLORER",
            )
        )
        spoken_res = res.get("spoken") if isinstance(res, dict) else None
        if isinstance(res, dict) and not res.get("ok", True):
            self.controller.announce(spoken_res or "Falha ao anexar camada de voz na fala.")
            return
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res:
            self.controller.announce(spoken_res)
