# Role: controller
"""Mixin de busca síncrona e assíncrona na Biblioteca da Comunidade."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List
import wx

import backend.main as bm
from backend.services.voice_catalog_policy import (
    AGE_FILTERS,
    COMMUNITY_CATEGORY_FILTERS,
    COMMUNITY_VOICE_SORT_OPTIONS,
    GENDER_FILTERS,
    LANGUAGE_FILTERS,
)
from ui_wx.dialogs.voice_catalog.catalog_defaults import DEFAULT_COMMUNITY_VOICES
from ui_wx.focus_guard import is_window_alive

_LOGGER = logging.getLogger(__name__)


class CommunitySearchMixin:
    """Temporizador de busca, requisições assíncronas e aplicação de resultados da Comunidade."""

    def _on_comm_search_text(self, _event: wx.CommandEvent) -> None:
        if self._suppress_search_text_event:
            return
        if self.IsShown():
            self._comm_debounce_timer.StartOnce(300)
        else:
            self._search_comm_voices(announce_res=False)

    def _on_comm_debounce_timer(self, _event: wx.TimerEvent) -> None:
        self._trigger_comm_search_async(announce_res=True)

    def _comm_query_params(self) -> Dict[str, Any]:
        return {
            "q": self.comm_search_input.GetValue().strip(),
            "gender": GENDER_FILTERS[self.comm_gender_idx]["id"],
            "age": AGE_FILTERS[self.comm_age_idx]["id"],
            "language": LANGUAGE_FILTERS[self.comm_lang_idx]["id"],
            "category": COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["id"],
            "sort_by": COMMUNITY_VOICE_SORT_OPTIONS[
                max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, self.comm_sort_idx))
            ]["id"],
            "page_size": max(1, self.comm_page_size),
        }

    def _trigger_comm_search_async(self, announce_res: bool = False) -> None:
        timer = getattr(self, "_comm_debounce_timer", None)
        if timer is not None and hasattr(timer, "IsRunning") and timer.IsRunning():
            timer.Stop()
        params = self._comm_query_params()
        req_seq = int(getattr(self, "_comm_search_seq", 0)) + 1
        self._comm_search_seq = req_seq
        self._comm_load_token = int(getattr(self, "_comm_load_token", 0)) + 1
        self._comm_loading_more = False
        self._comm_searching_async = True

        def _worker() -> None:
            has_more_flag, fetched_page, total_cnt = False, 0, 0
            try:
                res = bm.get_community_voices(
                    search=params["q"],
                    page=0,
                    page_size=params["page_size"],
                    gender=params["gender"],
                    age=params["age"],
                    language=params["language"],
                    category=params["category"],
                    sort_by=params["sort_by"],
                )
                items = res.get("items") or res.get("voices") or []
                has_more_flag = bool(res.get("has_more", False))
                fetched_page = int(res.get("page", 0))
                total_cnt = int(res.get("total_count", len(items)))
            except Exception as exc:
                _LOGGER.debug("Erro ao buscar vozes da comunidade em background: %s", exc)
                items = list(DEFAULT_COMMUNITY_VOICES)
                total_cnt = len(items)

            def _apply_ui() -> None:
                try:
                    if not is_window_alive(self):
                        return
                    cur_seq = getattr(self, "_comm_search_seq", 0)
                    if req_seq == cur_seq:
                        self._comm_searching_async = False
                except RuntimeError as dead_exc:
                    _LOGGER.debug("Janela da comunidade destruída antes de aplicar resultados: %s", dead_exc)
                    return
                if req_seq != cur_seq:
                    return
                self._apply_comm_results(
                    params["q"],
                    items,
                    announce_res=announce_res,
                    has_more=has_more_flag,
                    page=fetched_page,
                    total_count=total_cnt,
                )

            try:
                wx.CallAfter(_apply_ui)
            except (AssertionError, RuntimeError) as call_exc:
                try:
                    if is_window_alive(self) and req_seq == getattr(self, "_comm_search_seq", 0):
                        self._comm_searching_async = False
                except RuntimeError as dead_exc:
                    _LOGGER.debug("Janela da comunidade já destruída no fallback de CallAfter: %s", dead_exc)
                _LOGGER.debug("wx.App indisponível ao aplicar busca da comunidade: %s", call_exc)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_comm_results(
        self,
        q: str,
        items: List[Dict[str, Any]],
        announce_res: bool = False,
        has_more: bool = False,
        page: int = 0,
        total_count: int = 0,
    ) -> None:
        # Invalida qualquer lote de paginação pendente antes de substituir a lista base.
        self._comm_load_token = int(getattr(self, "_comm_load_token", 0)) + 1
        self._comm_loading_more = False
        if isinstance(items, list) and items:
            self.comm_voices = list(items)
            self.comm_has_more = bool(has_more)
            self.comm_page = max(0, int(page))
            self.comm_total_count = max(len(self.comm_voices), int(total_count))
        else:
            self.comm_voices = []
            self.comm_has_more = False
            self.comm_page = 0
            self.comm_total_count = 0
        self.comm_selected_idx = 0
        self._populate_comm_list()
        self._update_comm_pagination_ui()
        if announce_res:
            filter_parts = []
            if self.comm_gender_idx > 0:
                filter_parts.append(GENDER_FILTERS[self.comm_gender_idx]["label"])
            if self.comm_age_idx > 0:
                filter_parts.append(AGE_FILTERS[self.comm_age_idx]["label"])
            if self.comm_cat_idx > 0:
                filter_parts.append(COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["label"])
            filter_summary = f", Filtro: {', '.join(filter_parts)}" if filter_parts else ""
            if self.comm_voices:
                more_note = (
                    f"{len(self.comm_voices)} vozes carregadas{filter_summary}, há mais páginas (F6 ou Seta Baixo no fim carrega mais {self.comm_page_size})"
                    if self.comm_has_more
                    else f"{len(self.comm_voices)} vozes{filter_summary}"
                )
                self.controller.announce(
                    f"Biblioteca da Comunidade ({more_note}). {self._format_comm_voice_lean(0)}"
                )
            else:
                self.controller.announce(
                    f"Nenhuma voz encontrada na Comunidade para este filtro{filter_summary}. Pressione F3 para limpar filtros ou F2 para alterar."
                )

    def _search_comm_voices(self, announce_res: bool = False) -> None:
        timer = getattr(self, "_comm_debounce_timer", None)
        if timer is not None and hasattr(timer, "IsRunning") and timer.IsRunning():
            timer.Stop()
        self._comm_search_seq = int(getattr(self, "_comm_search_seq", 0)) + 1
        self._comm_load_token = int(getattr(self, "_comm_load_token", 0)) + 1
        self._comm_loading_more = False
        self._comm_searching_async = False
        params = self._comm_query_params()
        has_more_flag, fetched_page, total_cnt = False, 0, 0
        try:
            res = bm.get_community_voices(
                search=params["q"],
                page=0,
                page_size=params["page_size"],
                gender=params["gender"],
                age=params["age"],
                language=params["language"],
                category=params["category"],
                sort_by=params["sort_by"],
            )
            items = res.get("items") or res.get("voices") or []
            has_more_flag = bool(res.get("has_more", False))
            fetched_page = int(res.get("page", 0))
            total_cnt = int(res.get("total_count", len(items)))
        except Exception as exc:
            _LOGGER.debug("Erro ao buscar vozes da comunidade: %s", exc)
            items = list(DEFAULT_COMMUNITY_VOICES)
            total_cnt = len(items)
        self._apply_comm_results(
            params["q"],
            items,
            announce_res=announce_res,
            has_more=has_more_flag,
            page=fetched_page,
            total_count=total_cnt,
        )
