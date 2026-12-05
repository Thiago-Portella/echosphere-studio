# Role: controller
"""Diálogo Acessível de Ficha Técnica, Capítulos e Metadados (`Alt+M`)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import wx

from backend.engine.broadcast_chapter_policy import extract_scene_chapters
from backend.engine.dialogue_hygiene_policy import HYGIENE_MODES
from backend.services.studio_pro_service import update_publication_metadata
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

_DEFAULT_HYGIENE_OPTIONS = [m for m in HYGIENE_MODES if m[0] != "INHERIT"]


class PublicationMetadataDialog(wx.Dialog):
    """Gerencia ficha técnica editorial, higiene vocal padrão e capítulos por cena."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Ficha Técnica, Capítulos e Metadados de Publicação (Alt+M)",
            size=(720, 610),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self._build_ui()
        self.CentreOnParent()
        self.controller.record_telemetry(
            "FOCUS_CHANGE", "PublicationMetadataDialog aberto", active_element_id="pub-meta-title"
        )
        self.controller.announce(
            "Ficha Técnica e Metadados de Publicação aberta. Preencha autor, diretor, série, episódio e higiene padrão.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_title)

    def _build_ui(self) -> None:
        proj = self.controller.project
        st = proj.settings
        root = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(rows=9, cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1, 1)

        self.txt_title = wx.TextCtrl(self, value=proj.title or "")
        self.txt_title.SetName("Título da Obra")
        grid.Add(wx.StaticText(self, label="&Título da Obra:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_title, 1, wx.EXPAND)

        self.txt_author = wx.TextCtrl(self, value=getattr(st, "publication_author", "") or "")
        self.txt_author.SetName("Autor ou Roteirista")
        grid.Add(wx.StaticText(self, label="&Autor / Roteirista:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_author, 1, wx.EXPAND)

        self.txt_director = wx.TextCtrl(self, value=getattr(st, "publication_director", "") or "")
        self.txt_director.SetName("Diretor de Áudio / Engenheiro")
        grid.Add(wx.StaticText(self, label="&Diretor / Engenheiro:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_director, 1, wx.EXPAND)

        self.txt_series = wx.TextCtrl(self, value=getattr(st, "publication_series", "") or "")
        self.txt_series.SetName("Série ou Coleção")
        grid.Add(wx.StaticText(self, label="&Série / Coleção:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_series, 1, wx.EXPAND)

        self.txt_episode = wx.TextCtrl(self, value=str(getattr(st, "publication_episode", 1) or 1))
        self.txt_episode.SetName("Número do Episódio")
        grid.Add(wx.StaticText(self, label="&Episódio:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_episode, 1, wx.EXPAND)

        self.txt_year = wx.TextCtrl(self, value=str(getattr(st, "publication_year", 2026) or 2026))
        self.txt_year.SetName("Ano de Publicação")
        grid.Add(wx.StaticText(self, label="&Ano:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_year, 1, wx.EXPAND)

        self.txt_copyright = wx.TextCtrl(self, value=getattr(st, "publication_copyright", "") or "")
        self.txt_copyright.SetName("Direitos Autorais")
        grid.Add(wx.StaticText(self, label="Di&reitos Autorais:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.txt_copyright, 1, wx.EXPAND)

        self.txt_synopsis = wx.TextCtrl(self, value=getattr(st, "publication_synopsis", "") or "", style=wx.TE_MULTILINE, size=(-1, 65))
        self.txt_synopsis.SetName("Sinopse da Obra")
        grid.Add(wx.StaticText(self, label="Si&nopse:"), 0, wx.ALIGN_TOP | wx.TOP, 4)
        grid.Add(self.txt_synopsis, 1, wx.EXPAND)

        hyg_labels = [lbl for _, lbl, _, _ in _DEFAULT_HYGIENE_OPTIONS]
        self.choice_hygiene = wx.Choice(self, choices=hyg_labels)
        self.choice_hygiene.SetName("Higiene Acústica Padrão do Projeto")
        cur_def = str(getattr(st, "default_hygiene_mode", "SMOOTH") or "SMOOTH").upper()
        sel_h = next((i for i, item in enumerate(_DEFAULT_HYGIENE_OPTIONS) if item[0] == cur_def), 1)
        self.choice_hygiene.SetSelection(sel_h)
        grid.Add(wx.StaticText(self, label="&Higiene Padrão:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.choice_hygiene, 1, wx.EXPAND)
        root.Add(grid, 0, wx.ALL | wx.EXPAND, 10)

        self.chk_embed = wx.CheckBox(self, label="&Embutir Ficha Técnica, Capítulos por Cena e Marcadores BWF Cue ao exportar")
        self.chk_embed.SetValue(bool(getattr(st, "embed_chapters_on_export", True)))
        root.Add(self.chk_embed, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        scenes = [sc for act in proj.acts for sc in act.scenes]
        chapters = extract_scene_chapters(scenes)
        cast_summary = ", ".join(f"{m.speaker} ({m.voice_name})" for m in (proj.voice_cast or {}).values()) or "Sem vozes escaladas"
        ch_lines = [f"{ch['index']:02d}. {ch['title']} ({ch['start_ms'] / 1000.0:.1f}s–{ch['end_ms'] / 1000.0:.1f}s)" for ch in chapters]
        summary_txt = f"Elenco: {cast_summary}\nCapítulos ({len(chapters)}):\n" + "\n".join(ch_lines)
        self.txt_summary = wx.TextCtrl(self, value=summary_txt, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 95))
        self.txt_summary.SetName("Resumo de Elenco e Capítulos por Cena")
        root.Add(self.txt_summary, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_save = wx.Button(self, wx.ID_OK, label="&Salvar Ficha Técnica (Ctrl+S / Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        self.btn_save.SetDefault()
        btns.AddStretchSpacer(1)
        btns.Add(self.btn_cancel, 0, wx.RIGHT, 8)
        btns.Add(self.btn_save, 0)
        root.Add(btns, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(root)

        self.btn_save.Bind(wx.EVT_BUTTON, self._on_save)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self._origin_restored = False

    @staticmethod
    def _parse_int(raw: str, fallback: int) -> int:
        digits = "".join(ch for ch in (raw or "") if ch.isdigit())
        return int(digits) if digits else fallback

    def _on_save(self, _event: Optional[Any] = None) -> None:
        h_idx = max(0, min(len(_DEFAULT_HYGIENE_OPTIONS) - 1, self.choice_hygiene.GetSelection()))
        self.controller.state.push_undo("Atualizar ficha técnica e metadados")
        res = update_publication_metadata(
            self.controller.project,
            {
                "title": self.txt_title.GetValue().strip(),
                "author": self.txt_author.GetValue().strip(),
                "director": self.txt_director.GetValue().strip(),
                "series": self.txt_series.GetValue().strip(),
                "episode": self._parse_int(self.txt_episode.GetValue(), 1),
                "year": self._parse_int(self.txt_year.GetValue(), 2026),
                "copyright": self.txt_copyright.GetValue().strip(),
                "synopsis": self.txt_synopsis.GetValue().strip(),
                "embed_chapters": self.chk_embed.GetValue(),
                "default_hygiene_mode": _DEFAULT_HYGIENE_OPTIONS[h_idx][0],
            },
            audio_engine=self.controller.audio_engine,
        )
        self.controller.state.auto_save()
        self.controller._notify_state_change()
        self._close_and_restore(wx.ID_OK, res.get("spoken", "Ficha técnica salva."))

    def _on_cancel(self, _event: Optional[Any] = None) -> None:
        self._close_and_restore(wx.ID_CANCEL, "Edição de ficha técnica cancelada.")

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        schedule_safe_focus(self.origin_control)
        self.controller.record_focus_change(self.origin_element_id)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _close_and_restore(self, code: int, spoken: str) -> None:
        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(code)
        else:
            self.Close()
        if spoken:
            self.controller.announce(spoken)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._on_cancel()
            return
        if code == ord("S") and event.ControlDown():
            if not is_rep:
                self._on_save()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, (wx.Button, wx.Choice)):
                event.Skip()
                return
            if focused in (self.txt_synopsis, self.txt_summary) and not event.ControlDown():
                event.Skip()
                return
            if not is_rep:
                self._on_save()
            return
        event.Skip()
