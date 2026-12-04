# Role: controller
"""Mixin de paginação da Biblioteca da Comunidade em lotes de 30 vozes."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional, Tuple
import wx

import backend.main as bm
from ui_wx.focus_guard import is_window_alive

_LOGGER = logging.getLogger(__name__)


class CommunityPagingMixin:
    """Atualização de rótulo de paginação e carregamento progressivo da Comunidade."""

    def _update_comm_pagination_ui(self) -> None:
        btn = getattr(self, "btn_comm_load_more", None)
        if not is_window_alive(btn):
            return
        if self.comm_has_more:
            btn.SetLabel(
                f"Carregar &Mais (+{self.comm_page_size}) [Pág. {self.comm_page + 1}, {len(self.comm_voices)}+ vozes] (F6)"
            )
        else:
            btn.SetLabel(f"Fim da Lista ({len(self.comm_voices)} vozes)")
        btn.Enable(True)

    def load_more_comm_voices(self, announce_res: bool = True, sync: Optional[bool] = None) -> bool:
        """Carrega a próxima página (+30 vozes) e posiciona o cursor na primeira voz do novo lote."""
        if self._comm_loading_more or getattr(self, "_comm_searching_async", False):
            return False
        if not self.comm_has_more:
            if announce_res:
                self.controller.announce(
                    f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes carregadas, não há mais páginas). "
                    f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                )
            self.controller.record_client_action(
                "COMMUNITY_VOICES_PAGE_END",
                f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                {"total_loaded": len(self.comm_voices), "page": self.comm_page},
            )
            return False

        params = self._comm_query_params()
        existing_ids = {str(v.get("voice_id", "")) for v in self.comm_voices if v.get("voice_id")}
        start_next_page = self.comm_page + 1
        req_seq = int(getattr(self, "_comm_search_seq", 0))
        load_token = int(getattr(self, "_comm_load_token", 0)) + 1
        self._comm_load_token = load_token

        def _fetch_next_batch() -> Tuple[List[Dict[str, Any]], int, bool, int]:
            cur_p = start_next_page
            collected: List[Dict[str, Any]] = []
            has_more_flag = False
            total_cnt = self.comm_total_count
            seen = set(existing_ids)
            attempts = 0
            while attempts < 3:
                res = bm.get_community_voices(
                    search=params["q"],
                    page=cur_p,
                    page_size=params["page_size"],
                    gender=params["gender"],
                    age=params["age"],
                    language=params["language"],
                    category=params["category"],
                    sort_by=params["sort_by"],
                )
                batch = res.get("items") or res.get("voices") or []
                has_more_flag = bool(res.get("has_more", False))
                cur_p = int(res.get("page", cur_p))
                total_cnt = max(total_cnt, int(res.get("total_count", 0)))
                for it in batch:
                    vid = str(it.get("voice_id", ""))
                    if vid and vid in seen:
                        continue
                    if vid:
                        seen.add(vid)
                    collected.append(it)
                if collected or not has_more_flag or not batch:
                    break
                cur_p += 1
                attempts += 1
            return collected, cur_p, has_more_flag, total_cnt

        def _apply_batch(new_items: List[Dict[str, Any]], final_page: int, has_more_flag: bool, total_cnt: int) -> bool:
            try:
                if int(getattr(self, "_comm_load_token", 0)) == load_token:
                    self._comm_loading_more = False
            except RuntimeError as exc:
                _LOGGER.debug("Diálogo destruído ao limpar estado de paginação: %s", exc)
                return False
            if not is_window_alive(self):
                return False
            if (
                req_seq != int(getattr(self, "_comm_search_seq", 0))
                or load_token != int(getattr(self, "_comm_load_token", 0))
            ):
                return False
            if not new_items:
                self.comm_has_more = False
                self._update_comm_pagination_ui()
                if announce_res:
                    self.controller.announce(
                        f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes carregadas, não há mais páginas). "
                        f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                    )
                self.controller.record_client_action(
                    "COMMUNITY_VOICES_PAGE_END",
                    f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                    {"total_loaded": len(self.comm_voices), "page": self.comm_page},
                )
                return False

            first_new_idx = len(self.comm_voices)
            self.comm_voices.extend(new_items)
            self.comm_page = final_page
            self.comm_has_more = has_more_flag
            self.comm_total_count = max(len(self.comm_voices), total_cnt)
            self.comm_selected_idx = first_new_idx
            self._populate_comm_list()
            self._update_comm_pagination_ui()
            self._focus_comm_list()
            self.controller.record_client_action(
                "COMMUNITY_VOICES_LOAD_MORE",
                f"Carregadas mais {len(new_items)} vozes da Comunidade (página {self.comm_page + 1}, total {len(self.comm_voices)})",
                {"page": self.comm_page + 1, "added_count": len(new_items), "total_loaded": len(self.comm_voices), "has_more": self.comm_has_more, "selected_idx": self.comm_selected_idx},
            )
            if announce_res:
                self.controller.announce(
                    f"Carregadas mais {len(new_items)} vozes (página {self.comm_page + 1}, total {len(self.comm_voices)}). "
                    f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                )
            return True

        use_sync = (not self.IsShown()) if sync is None else bool(sync)
        self._comm_loading_more = True
        if use_sync:
            try:
                new_items, final_page, has_more_flag, total_cnt = _fetch_next_batch()
            except Exception as exc:
                _LOGGER.debug("Erro síncrono ao paginar comunidade: %s", exc)
                new_items, final_page, has_more_flag, total_cnt = [], self.comm_page, False, len(self.comm_voices)
            return _apply_batch(new_items, final_page, has_more_flag, total_cnt)

        if announce_res:
            self.controller.announce(f"Carregando página {start_next_page + 1} de vozes da comunidade...")

        def _worker() -> None:
            try:
                new_items, final_page, has_more_flag, total_cnt = _fetch_next_batch()
            except Exception as exc:
                _LOGGER.debug("Erro em background ao paginar comunidade: %s", exc)
                new_items, final_page, has_more_flag, total_cnt = [], self.comm_page, False, len(self.comm_voices)
            try:
                wx.CallAfter(lambda: _apply_batch(new_items, final_page, has_more_flag, total_cnt))
            except (AssertionError, RuntimeError) as call_exc:
                if int(getattr(self, "_comm_load_token", 0)) == load_token:
                    self._comm_loading_more = False
                _LOGGER.debug("wx.App indisponível ao aplicar lote da comunidade: %s", call_exc)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def next_comm_page_or_load_more(self, sync: Optional[bool] = None) -> bool:
        """Avança para o próximo lote de 30 vozes já carregado na lista ou busca a próxima página na API."""
        self._focus_comm_list()
        ps = max(1, self.comm_page_size)
        cur_block = self.comm_selected_idx // ps
        next_block_start = (cur_block + 1) * ps
        if next_block_start < len(self.comm_voices):
            self._select_comm_row(next_block_start)
            page_num = (next_block_start // ps) + 1
            self.controller.record_client_action(
                "COMMUNITY_VOICES_NEXT_BLOCK",
                f"Avançou para página {page_num} da Comunidade",
                {"page": page_num, "selected_idx": next_block_start, "total_loaded": len(self.comm_voices)},
            )
            self.controller.announce(
                f"Página {page_num} ({len(self.comm_voices)} vozes carregadas). {self._format_comm_voice_lean(self.comm_selected_idx)}"
            )
            return True
        return self.load_more_comm_voices(announce_res=True, sync=sync)

    def prev_comm_page_block(self) -> bool:
        """Retrocede para o início do lote anterior de 30 vozes na lista da Comunidade."""
        self._focus_comm_list()
        if not self.comm_voices:
            self._announce_comm_voice(-1)
            return False
        ps = max(1, self.comm_page_size)
        cur_block = self.comm_selected_idx // ps
        if cur_block > 0:
            target_idx = (cur_block - 1) * ps
            page_num = cur_block
            self._select_comm_row(target_idx)
            self.controller.record_client_action(
                "COMMUNITY_VOICES_PREV_BLOCK",
                f"Voltou para página {page_num} da Comunidade",
                {"page": page_num, "selected_idx": target_idx, "total_loaded": len(self.comm_voices)},
            )
            self.controller.announce(
                f"Página {page_num} ({len(self.comm_voices)} vozes carregadas). {self._format_comm_voice_lean(self.comm_selected_idx)}"
            )
            return True
        self._select_comm_row(0)
        self.controller.announce(f"Primeira página (início da lista). {self._format_comm_voice_lean(0)}")
        return False
