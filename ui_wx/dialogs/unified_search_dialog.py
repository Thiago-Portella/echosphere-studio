# Role: controller
"""Diálogo de Busca Unificada no Roteiro Vivo (Ctrl+F)."""

from __future__ import annotations

from functools import lru_cache
import unicodedata
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple
import wx

from ui_wx.focus_guard import schedule_safe_focus
from ui_wx.script_text import extract_audio_tags, get_line_speakers

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


@lru_cache(maxsize=4096)
def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


FILTER_OPTIONS = [
    "Tudo (Texto, Personagem, Tags e Comentários)",
    "Apenas Texto da Fala",
    "Apenas Nome do Personagem",
    "Apenas Tags de Instrução [...]",
    "Apenas Comentários do Editor //",
]


class UnifiedSearchDialog(wx.Dialog):
    """Diálogo nativo wxPython de busca unificada no Roteiro Vivo (Ctrl+F)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_jump: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_select_speaker: Optional[Callable[[str], None]] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        initial_query: str = "",
    ) -> None:
        super().__init__(parent, title="Busca Unificada no Roteiro Vivo (Ctrl+F)", size=(820, 540), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.on_jump = on_jump
        self.on_select_speaker = on_select_speaker
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.matches: List[Dict[str, Any]] = []
        self.selected_match_idx: int = 0
        self._updating = False
        self._last_search_key: Optional[Tuple[str, int]] = None
        self._search_index: List[Dict[str, Any]] = self._build_search_index()

        self._build_ui(initial_query=initial_query)
        self.CentreOnParent()
        self.controller.record_telemetry("FOCUS_CHANGE", "UnifiedSearchDialog aberto", active_element_id="search-dialog-query")
        self.controller.announce("Busca no Roteiro Vivo aberta. Digite o termo de busca, use Setas para navegar nas ocorrências e Enter para saltar.", assertive=False)
        schedule_safe_focus(self.txt_query)

    def _build_search_index(self) -> List[Dict[str, Any]]:
        index: List[Dict[str, Any]] = []
        for act in self.controller.project.acts:
            for sc_idx, sc in enumerate(act.scenes):
                sc_title = sc.title or f"Cena {sc_idx + 1}"
                for line in sc.lines:
                    comments_norm: List[Tuple[str, str]] = []
                    if "//" in line.text:
                        part = line.text.split("//", 1)[1]
                        comments_norm.append((part, _norm(part)))
                    for note in getattr(line, "editor_notes", []):
                        comments_norm.append((note, _norm(note)))
                    index.append({
                        "act_id": act.id, "scene_id": sc.id, "scene_title": sc_title,
                        "line_id": line.id, "speaker": line.speaker, "text": line.text,
                        "norm_text": _norm(line.text),
                        "words_norm": [(_norm(w.text), w.id, i) for i, w in enumerate(line.words)],
                        "first_word_id": line.words[0].id if line.words else None,
                        "norm_speaker": _norm(line.speaker),
                        "norm_speakers": [_norm(s) for s in get_line_speakers(line)],
                        "tags_norm": [(t, _norm(t)) for t in extract_audio_tags(line.text)],
                        "comments_norm": comments_norm,
                    })
        return index

    def _focus_input(self) -> None:
        schedule_safe_focus(self.txt_query, delay_ms=0)

    def _build_ui(self, initial_query: str = "") -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        # Barra superior com campo de busca e filtro
        top_sizer = wx.BoxSizer(wx.HORIZONTAL)

        lbl_query = wx.StaticText(self, label="&Termo de Busca:")
        self.txt_query = wx.TextCtrl(self, value=initial_query)
        self.txt_query.SetName("Campo de Busca no Roteiro")

        lbl_filter = wx.StaticText(self, label="&Filtro:")
        self.choice_filter = wx.Choice(self, choices=FILTER_OPTIONS)
        self.choice_filter.SetName("Filtro por Categoria de Busca")
        self.choice_filter.SetSelection(0)

        top_sizer.Add(lbl_query, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        top_sizer.Add(self.txt_query, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        top_sizer.Add(lbl_filter, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        top_sizer.Add(self.choice_filter, 0, wx.ALIGN_CENTER_VERTICAL)

        root_sizer.Add(top_sizer, 0, wx.EXPAND | wx.ALL, 10)

        # Lista de ocorrências
        self.results_list = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.results_list.SetName("Resultados da Busca no Roteiro")
        self.results_list.InsertColumn(0, "Cena / Fala", width=140)
        self.results_list.InsertColumn(1, "Personagem", width=160)
        self.results_list.InsertColumn(2, "Trecho Encontrado", width=360)
        self.results_list.InsertColumn(3, "Tipo", width=120)

        root_sizer.Add(self.results_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # Barra de botões
        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_jump = wx.Button(self, wx.ID_OK, label="&Ir para Ocorrência (Enter)")
        self.btn_jump.SetDefault()
        self.btn_select_speaker = wx.Button(
            self,
            label="&Selecionar Todas as Falas do Personagem (Alt+S)",
        )
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")

        btn_sizer.Add(self.btn_select_speaker, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_close, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        btn_sizer.Add(self.btn_jump, 0, wx.ALIGN_CENTER_VERTICAL)

        root_sizer.Add(btn_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.SetSizer(root_sizer)

        # Bindings
        self.txt_query.Bind(wx.EVT_TEXT, self._on_query_changed)
        self.choice_filter.Bind(wx.EVT_CHOICE, self._on_query_changed)
        self.results_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.results_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_item_activated)
        self.btn_jump.Bind(wx.EVT_BUTTON, self._on_jump_click)
        self.btn_select_speaker.Bind(wx.EVT_BUTTON, self._on_select_speaker_click)
        self.btn_close.Bind(wx.EVT_BUTTON, self._on_close_click)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

        if initial_query:
            self._perform_search()

    def _on_query_changed(self, _event: wx.CommandEvent) -> None:
        self._perform_search()

    def _perform_search(self) -> None:
        query = self.txt_query.GetValue().strip()
        norm_q = _norm(query)
        filter_idx = self.choice_filter.GetSelection()
        search_key = (norm_q, filter_idx)
        if search_key == self._last_search_key:
            return
        self._last_search_key = search_key

        self.matches.clear()

        if not norm_q:
            self.results_list.DeleteAllItems()
            return

        for rec in self._search_index:
            matched_text_here = False
            if filter_idx in (0, 1) and norm_q in rec["norm_text"]:
                matched_text_here = True
                w_idx, w_id = 0, None
                for wn, wid, i_w in rec["words_norm"]:
                    if norm_q in wn:
                        w_idx, w_id = i_w, wid
                        break
                self.matches.append(
                    {
                        "act_id": rec["act_id"],
                        "scene_id": rec["scene_id"],
                        "scene_title": rec["scene_title"],
                        "line_id": rec["line_id"],
                        "speaker": rec["speaker"],
                        "text": rec["text"],
                        "word_idx": w_idx,
                        "word_id": w_id,
                        "match_type": "Texto",
                        "snippet": rec["text"][:60],
                        "preview": rec["text"][:60],
                    }
                )

            if filter_idx in (0, 2) and not matched_text_here:
                if norm_q in rec["norm_speaker"] or any(norm_q in ns for ns in rec["norm_speakers"]):
                    self.matches.append(
                        {
                            "act_id": rec["act_id"],
                            "scene_id": rec["scene_id"],
                            "scene_title": rec["scene_title"],
                            "line_id": rec["line_id"],
                            "speaker": rec["speaker"],
                            "text": rec["text"],
                            "word_idx": 0,
                            "word_id": rec["first_word_id"],
                            "match_type": "Personagem",
                            "snippet": f"Personagem: {rec['speaker']}",
                            "preview": f"Personagem: {rec['speaker']}",
                        }
                    )

            if filter_idx in (0, 3):
                for t, t_norm in rec["tags_norm"]:
                    if norm_q in t_norm:
                        self.matches.append(
                            {
                                "act_id": rec["act_id"],
                                "scene_id": rec["scene_id"],
                                "scene_title": rec["scene_title"],
                                "line_id": rec["line_id"],
                                "speaker": rec["speaker"],
                                "text": rec["text"],
                                "word_idx": 0,
                                "word_id": rec["first_word_id"],
                                "match_type": "Tag",
                                "snippet": f"[{t}] na fala de {rec['speaker']}",
                                "preview": f"[{t}] na fala de {rec['speaker']}",
                            }
                        )
                        break

            if filter_idx in (0, 4):
                for comment_part, c_norm in rec["comments_norm"]:
                    if norm_q in c_norm:
                        snip = f"//{comment_part.strip()[:50]}"
                        self.matches.append(
                            {
                                "act_id": rec["act_id"],
                                "scene_id": rec["scene_id"],
                                "scene_title": rec["scene_title"],
                                "line_id": rec["line_id"],
                                "speaker": rec["speaker"],
                                "text": rec["text"],
                                "word_idx": 0,
                                "word_id": rec["first_word_id"],
                                "match_type": "Comentário",
                                "snippet": snip,
                                "preview": snip,
                            }
                        )
                        break

        # Atualiza a ListCtrl com os resultados
        self.results_list.Freeze()
        try:
            self.results_list.DeleteAllItems()
            for idx, m in enumerate(self.matches):
                row = self.results_list.InsertItem(idx, f"{m['scene_title']}")
                self.results_list.SetItem(row, 1, m["speaker"])
                self.results_list.SetItem(row, 2, m["snippet"])
                self.results_list.SetItem(row, 3, m["match_type"])
            if self.matches:
                self.selected_match_idx = 0
                self.results_list.Select(0)
                self.results_list.Focus(0)
        finally:
            self.results_list.Thaw()

        if self.matches:
            self.controller.announce(
                f"{len(self.matches)} ocorrência(s) encontrada(s). Pressione Enter para saltar ou Setas para navegar.",
                assertive=False,
            )
        else:
            self.controller.announce(f"Nenhuma ocorrência encontrada para '{query}'.", assertive=False)

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        idx = event.GetIndex()
        if 0 <= idx < len(self.matches):
            self.selected_match_idx = idx
            m = self.matches[idx]
            self.controller.announce(
                f"{idx + 1} de {len(self.matches)}: {m['scene_title']}, {m['speaker']}: {m['snippet']} ({m['match_type']}).",
                assertive=True,
            )
        event.Skip()

    def _on_item_activated(self, _event: wx.ListEvent) -> None:
        self._do_jump()

    @property
    def filtered_matches(self) -> List[Dict[str, Any]]:
        return self.matches

    @property
    def txt_search(self) -> wx.TextCtrl:
        return self.txt_query

    @property
    def list_results(self) -> wx.ListCtrl:
        return self.results_list

    @property
    def all_records(self) -> List[Dict[str, Any]]:
        records = []
        for act in self.controller.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    records.append({"line_id": ln.id, "speaker": ln.speaker, "text": ln.text})
        return records

    def _on_jump_click(self, _event: Optional[Any] = None) -> None:
        self._do_jump()

    def _do_jump(self) -> None:
        if not self.matches:
            self.controller.announce("Nenhuma ocorrência selecionada.")
            return
        idx = max(0, min(len(self.matches) - 1, self.selected_match_idx))
        match = self.matches[idx]

        if self.on_jump:
            self.on_jump(match)

        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _on_select_speaker_click(self, _event: Optional[Any] = None) -> None:
        speaker = ""
        if self.matches and 0 <= self.selected_match_idx < len(self.matches):
            speaker = self.matches[self.selected_match_idx]["speaker"]
        elif self.txt_query.GetValue().strip():
            speaker = self.txt_query.GetValue().strip()

        if not speaker:
            self.controller.announce("Nenhum personagem selecionado para selecionar em lote.")
            return

        if self.on_select_speaker:
            self.on_select_speaker(speaker)

        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _on_close_click(self, _event: Optional[Any] = None) -> None:
        self.controller.announce("Busca fechada.")
        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()

    def _restore_origin_focus(self) -> None:
        self.controller.record_focus_change(self.origin_element_id)
        schedule_safe_focus(self.origin_control)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        alt = event.AltDown()
        ctrl = event.ControlDown()
        try:
            self.controller.record_key_press(
                code,
                ctrl=ctrl,
                alt=alt,
                shift=event.ShiftDown(),
                is_repeat=event.IsAutoRepeat(),
            )
        except Exception:
            pass

        if code == wx.WXK_ESCAPE:
            self._on_close_click(event)
            return

        if code == ord("S") and alt and not ctrl:
            self._on_select_speaker_click(event)
            return

        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt:
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_jump", None):
                event.Skip()
                return
            self._do_jump()
            return

        event.Skip()
