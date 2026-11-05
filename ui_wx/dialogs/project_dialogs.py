"""Diálogos Nativos de Projeto e Edição de Roteiro no Echosphere Studio (wxPython).

Inclui:
- `NewProjectDialog` (Ctrl+N)
- `OpenProjectDialog` (Ctrl+O)
- `LineEditDialog` (F — Edição de texto e tags `[...]` + comentários `//`)
- `SpeakerEditDialog` (Shift+F — Edição do nome do personagem)
- `InsertLinesDialog` (Insert / Shift+Insert — Inserção de falas antes/depois com rascunho persistente)
- `PasteScriptDialog` (N — Colar/escrever roteiro na cena)
- `ImportAudioDialog` (I — Importar arquivo WAV/MP3 para a fala atual)
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.script_text import get_line_speakers
from ui_wx.voice_profile import normalize_nfkd


class NewProjectDialog(wx.Dialog):
    """Modal Ctrl+N para criar um novo projeto."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Novo Projeto (Ctrl+N)", size=(500, 200))
        self.controller = controller
        self.origin_control = origin_control
        self.created_title: Optional[str] = None

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label="Título do novo projeto (Enter cria, Escape cancela):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.title_input = wx.TextCtrl(
            self,
            value="",
            style=wx.TE_PROCESS_ENTER,
            name="Título do Novo Projeto",
        )
        sizer.Add(self.title_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Criar Projeto (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.controller.record_focus_change("new-project-title-input")
        self.controller.announce(
            "Novo projeto. Digite o título da história e pressione Enter para criar, ou Escape para cancelar."
        )

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        wx.CallLater(30, self.title_input.SetFocus)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._confirm()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _confirm(self) -> None:
        title = self.title_input.GetValue().strip() or "Novo Projeto"
        self.created_title = title
        self.controller.create_new_project(title)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Criação de novo projeto cancelada.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class OpenProjectDialog(wx.Dialog):
    """Modal Ctrl+O para pesquisar e abrir projetos salvos."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Abrir Projeto (Ctrl+O)",
            size=(660, 420),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_control = origin_control
        self.all_projects: List[Dict[str, Any]] = self.controller.list_projects()
        self.filtered_projects: List[Dict[str, Any]] = list(self.all_projects)
        self.selected_idx: int = 0

        for idx, p in enumerate(self.filtered_projects):
            if p.get("id") == self.controller.project.id or p.get("is_active"):
                self.selected_idx = idx
                break

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label="Pesquisar projeto salvo (Setas Cima/Baixo escolhem, Enter abre, Escape fecha):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.search_input = wx.TextCtrl(
            self,
            style=wx.TE_PROCESS_ENTER,
            name="Pesquisar Projeto",
        )
        sizer.Add(self.search_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.listbox = wx.ListBox(
            self,
            style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
            name="Projetos Salvos",
        )
        sizer.Add(self.listbox, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Abrir Projeto (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()
        self._populate_list()

        self.controller.record_focus_change("open-project-search-input")
        if self.filtered_projects:
            cur = self.filtered_projects[self.selected_idx]
            self.controller.announce(
                f"Abrir projeto ({len(self.filtered_projects)} disponíveis). "
                f"{self.selected_idx + 1} de {len(self.filtered_projects)}: {cur.get('title')}. "
                "Use Setas Cima e Baixo para escolher, Enter para abrir ou Escape para cancelar."
            )
        else:
            self.controller.announce("Nenhum projeto salvo encontrado.")

        self.search_input.Bind(wx.EVT_TEXT, self._on_search)
        self.search_input.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.listbox.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.listbox.Bind(wx.EVT_LISTBOX, self._on_list_select)
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._confirm())
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self.search_input.SetFocus)

    def _populate_list(self) -> None:
        self.listbox.Freeze()
        try:
            self.listbox.Clear()
            for idx, p in enumerate(self.filtered_projects):
                act = " [Ativo]" if p.get("id") == self.controller.project.id else ""
                lns = p.get("line_count", 0)
                self.listbox.Append(f"{idx + 1}. {p.get('title', 'Sem título')}{act} ({lns} falas — {p.get('filename', '')})")
            if self.filtered_projects:
                self.selected_idx = max(0, min(len(self.filtered_projects) - 1, self.selected_idx))
                self.listbox.SetSelection(self.selected_idx)
        finally:
            self.listbox.Thaw()

    def _announce_current(self) -> None:
        if not self.filtered_projects:
            self.controller.announce("Nenhum projeto encontrado.")
            return
        p = self.filtered_projects[self.selected_idx]
        act = " [Projeto atual]" if p.get("id") == self.controller.project.id else ""
        self.controller.announce(
            f"{self.selected_idx + 1} de {len(self.filtered_projects)}: {p.get('title')}{act}, {p.get('line_count', 0)} falas."
        )

    def _on_search(self, _event: wx.CommandEvent) -> None:
        q = normalize_nfkd(self.search_input.GetValue())
        if not q:
            self.filtered_projects = list(self.all_projects)
        else:
            self.filtered_projects = [
                p
                for p in self.all_projects
                if q in normalize_nfkd(str(p.get("title", ""))) or q in normalize_nfkd(str(p.get("filename", "")))
            ]
        self.selected_idx = 0
        self._populate_list()
        self._announce_current()

    def _on_list_select(self, _event: wx.CommandEvent) -> None:
        sel = self.listbox.GetSelection()
        if sel != wx.NOT_FOUND and 0 <= sel < len(self.filtered_projects):
            self.selected_idx = sel
            self._announce_current()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_DOWN and self.filtered_projects:
            self.selected_idx = (self.selected_idx + 1) % len(self.filtered_projects)
            self.listbox.SetSelection(self.selected_idx)
            self._announce_current()
            return
        if code == wx.WXK_UP and self.filtered_projects:
            self.selected_idx = (self.selected_idx - 1 + len(self.filtered_projects)) % len(self.filtered_projects)
            self.listbox.SetSelection(self.selected_idx)
            self._announce_current()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._confirm()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _confirm(self) -> None:
        if not self.filtered_projects:
            self._cancel()
            return
        chosen = self.filtered_projects[self.selected_idx]
        self.controller.open_project(
            filename=chosen.get("filename"),
            project_id=chosen.get("id"),
            title=chosen.get("title"),
        )
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Janela de abrir projeto fechada.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class LineEditDialog(wx.Dialog):
    """Modal F para editar o texto, tags `[...]` e comentários `//` da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Editar Fala de {line.speaker} (Tecla F)",
            size=(680, 230),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.line = line
        self.origin_control = origin_control
        self.on_done = on_done

        notes = [n.strip() for n in (getattr(line, "editor_notes", None) or []) if n and n.strip()]
        self.canonical_text = f"{line.text} // {' | '.join(notes)}" if notes else line.text
        self.draft_key = f"echosphere_draft_edit_{controller.project.id}_{line.id}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft is not None and saved_draft.strip() and saved_draft != self.canonical_text)
        initial_val = saved_draft if (has_draft and saved_draft is not None) else self.canonical_text

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"Texto da fala de {line.speaker} (use [sad], [whispers], etc. e // para comentários do editor).\n"
                "Enter = Salvar | Ctrl+Enter = Salvar e Gerar Voz | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.text_input = wx.TextCtrl(
            self,
            value=initial_val,
            style=wx.TE_PROCESS_ENTER,
            name=f"Editar fala de {line.speaker}",
        )
        sizer.Add(self.text_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_save = wx.Button(self, wx.ID_OK, label="&Salvar (Enter)")
        btn_synth = wx.Button(self, wx.ID_APPLY, label="Salvar e &Gerar Voz (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_save, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_synth, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        if has_draft:
            self.controller.record_client_action(
                "DRAFT_RESTORED",
                f"Rascunho de edição restaurado para {line.id}",
                {"field": "edit-line-text-input", "line_id": line.id},
            )
        notes_msg = ", com comentário do editor após barras duplas" if notes else ""
        draft_msg = " (rascunho anterior restaurado)" if has_draft else ""
        self.controller.announce(
            f"Editando fala de {line.speaker} ({len(line.text)} caracteres){notes_msg}{draft_msg}. "
            "Digite o texto com tags de instrução como [sad] ou [whispers] (use // para comentários do editor que não serão falados) "
            "e pressione Enter para salvar, Ctrl+Enter para salvar e gerar voz, ou Escape para cancelar."
        )
        self.controller.record_focus_change("edit-line-text-input", "SCRIPT")

        self.text_input.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_save.Bind(wx.EVT_BUTTON, lambda _e: self._submit(False))
        btn_synth.Bind(wx.EVT_BUTTON, lambda _e: self._submit(True))
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self._focus_input)

    def _focus_input(self) -> None:
        if self and self.text_input:
            self.text_input.SetFocus()
            self.text_input.SetInsertionPointEnd()

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.controller.write_draft(self.draft_key, self.text_input.GetValue())

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._submit(bool(event.ControlDown()))
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self, synthesize_now: bool) -> None:
        new_text = self.text_input.GetValue().strip()
        if not new_text:
            self._cancel()
            return
        self.controller.clear_draft(self.draft_key)
        if self.on_done:
            self.on_done(new_text, synthesize_now)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce(
            "Edição de texto cancelada (rascunho preservado). De volta ao Roteiro Vivo."
        )
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class SpeakerEditDialog(wx.Dialog):
    """Modal Shift+F para editar o nome do personagem da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent, title="Editar Nome do Personagem (Shift+F)", size=(500, 200))
        self.controller = controller
        self.line = line
        self.origin_control = origin_control
        self.on_done = on_done

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=f"Novo nome do personagem (atual: {line.speaker}). Enter salva, Escape cancela:",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.speaker_input = wx.TextCtrl(
            self,
            value=line.speaker,
            style=wx.TE_PROCESS_ENTER,
            name="Nome do Personagem",
        )
        sizer.Add(self.speaker_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Salvar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.controller.announce(
            f"Editando nome do personagem da fala (atual: {line.speaker}). "
            "Digite o novo nome do personagem e pressione Enter para salvar, ou Escape para cancelar."
        )
        self.controller.record_focus_change("edit-speaker-name-input", "SCRIPT")

        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self._focus_input)

    def _focus_input(self) -> None:
        if self and self.speaker_input:
            self.speaker_input.SetFocus()
            self.speaker_input.SelectAll()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self) -> None:
        new_spk = self.speaker_input.GetValue().strip().upper()
        if not new_spk:
            self._cancel()
            return
        if self.on_done:
            self.on_done(new_spk)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Edição de personagem cancelada. De volta ao Roteiro Vivo.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class InsertLinesDialog(wx.Dialog):
    """Modal Insert / Shift+Insert para inserir falas depois/antes da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        anchor_line: Any,
        line_idx_in_scene: int,
        total_in_scene: int,
        position: str = "after",  # 'after' | 'before'
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, str, bool], None]] = None,
    ) -> None:
        pos_word = "depois" if position == "after" else "antes"
        super().__init__(
            parent,
            title=f"Inserir Falas {pos_word.capitalize()} de {anchor_line.speaker}",
            size=(720, 360),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.anchor_line = anchor_line
        self.position = position
        self.origin_control = origin_control
        self.on_done = on_done

        self.draft_key = f"echosphere_draft_insert_{controller.project.id}_{anchor_line.id}_{position}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft and saved_draft.strip())

        sizer = wx.BoxSizer(wx.VERTICAL)
        spk = get_line_speakers(anchor_line)[0] or anchor_line.speaker
        lbl = wx.StaticText(
            self,
            label=(
                f"Inserir falas {pos_word} da fala de {anchor_line.speaker} ({line_idx_in_scene + 1} de {total_in_scene}).\n"
                f"Escreva uma fala por linha no formato PERSONAGEM: Texto (sem personagem, usa {spk}).\n"
                "Enter = Quebra linha | Ctrl+S = Inserir | Ctrl+Enter = Inserir e Gerar Vozes | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.textarea = wx.TextCtrl(
            self,
            value=saved_draft if (has_draft and saved_draft) else "",
            style=wx.TE_MULTILINE,
            name="Inserir Falas",
        )
        sizer.Add(self.textarea, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_insert = wx.Button(self, wx.ID_OK, label="&Inserir Falas (Ctrl+S)")
        btn_gen = wx.Button(self, wx.ID_APPLY, label="Inserir e &Gerar Vozes (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_insert, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_gen, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        if has_draft:
            self.controller.record_client_action(
                "DRAFT_RESTORED",
                f"Rascunho de inserção restaurado para {anchor_line.id}",
                {"field": "insert-lines-textarea", "line_id": anchor_line.id, "position": position},
            )
        draft_note = " (rascunho anterior restaurado)" if has_draft else ""
        self.controller.announce(
            f"Inserir falas {pos_word} da fala de {anchor_line.speaker} ({line_idx_in_scene + 1} de {total_in_scene}){draft_note}. "
            f"Escreva uma fala por linha no formato PERSONAGEM: Texto; sem personagem, usa {spk}. "
            "Enter quebra linha, Ctrl+S insere, Ctrl+Enter insere e gera as vozes, Escape cancela."
        )
        self.controller.record_focus_change("insert-lines-textarea", "SCRIPT")

        self.textarea.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_insert.Bind(wx.EVT_BUTTON, lambda _e: self._submit(False))
        btn_gen.Bind(wx.EVT_BUTTON, lambda _e: self._submit(True))
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self.textarea.SetFocus)

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.controller.write_draft(self.draft_key, self.textarea.GetValue())

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if event.ControlDown() and not event.AltDown():
            if code in (ord("S"), ord("s")):
                self._submit(False)
                return
            if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._submit(True)
                return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self, generate_now: bool) -> None:
        txt = self.textarea.GetValue().strip()
        if not txt:
            self.controller.announce("Nenhuma fala digitada para inserir.")
            return
        self.controller.clear_draft(self.draft_key)
        if self.on_done:
            self.on_done(self.position, txt, generate_now)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce(
            "Inserção de falas cancelada (rascunho preservado). De volta ao Roteiro Vivo."
        )
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class PasteScriptDialog(wx.Dialog):
    """Modal N para colar ou escrever novas linhas de roteiro no fim da cena."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        scene_id: str,
        scene_title: str,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Escrever ou Colar Roteiro em {scene_title} (Tecla N)",
            size=(720, 360),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.scene_id = scene_id
        self.origin_control = origin_control
        self.on_done = on_done

        self.draft_key = f"echosphere_draft_paste_{controller.project.id}_{scene_id}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft and saved_draft.strip())

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"Cole ou escreva novas falas para {scene_title} (formato PERSONAGEM: Fala).\n"
                "Ctrl+Enter ou Ctrl+S = Alinhar no Roteiro | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.textarea = wx.TextCtrl(
            self,
            value=saved_draft if (has_draft and saved_draft) else "",
            style=wx.TE_MULTILINE,
            name="Colar Roteiro",
        )
        sizer.Add(self.textarea, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Alinhar no Roteiro (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        draft_note = " (rascunho anterior restaurado)" if has_draft else ""
        self.controller.announce(
            f"Editor de Roteiro aberto{draft_note}. Digite ou cole falas no formato PERSONAGEM: Fala "
            "e pressione Ctrl+Enter para alinhar, ou Escape para cancelar."
        )
        self.controller.record_focus_change("paste-script-textarea", "SCRIPT")

        self.textarea.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self.textarea.SetFocus)

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.controller.write_draft(self.draft_key, self.textarea.GetValue())

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if event.ControlDown() and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, ord("S"), ord("s")):
            self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self) -> None:
        txt = self.textarea.GetValue().strip()
        if not txt:
            self._cancel()
            return
        self.controller.clear_draft(self.draft_key)
        if self.on_done:
            self.on_done(txt, self.scene_id)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Edição de roteiro cancelada. De volta ao Roteiro Vivo.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class ImportAudioDialog(wx.Dialog):
    """Modal I para importar um arquivo WAV/MP3 para a fala atual (com botão Procurar nativo do Windows)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        scene_id: str,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Importar Áudio para {line.speaker} (Tecla I)",
            size=(620, 220),
        )
        self.controller = controller
        self.line = line
        self.scene_id = scene_id
        self.origin_control = origin_control

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=f"Caminho do arquivo WAV/MP3 para a fala de {line.speaker} (Enter importa, Alt+P abre Procurar Arquivo):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.path_input = wx.TextCtrl(
            self,
            value="",
            style=wx.TE_PROCESS_ENTER,
            name="Caminho do Arquivo de Áudio",
        )
        btn_browse = wx.Button(self, label="&Procurar Arquivo...")
        row.Add(self.path_input, 1, wx.RIGHT | wx.EXPAND, 8)
        row.Add(btn_browse, 0)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Importar e Alinhar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.controller.announce(
            f"Importar áudio para a fala de {line.speaker}. Digite o caminho do arquivo de áudio "
            "ou pressione Tab para o botão Procurar Arquivo, Enter para alinhar, ou Escape para cancelar."
        )
        self.controller.record_focus_change("import-audio-input", "SCRIPT")

        btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self.path_input.SetFocus)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(
            self,
            "Selecionar arquivo de áudio",
            wildcard="Arquivos de Áudio (*.wav;*.mp3;*.flac;*.ogg)|*.wav;*.mp3;*.flac;*.ogg|Todos os arquivos (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.path_input.SetValue(dlg.GetPath())
                self.path_input.SetFocus()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() == self.path_input:
            self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self) -> None:
        path_val = self.path_input.GetValue().strip()
        if not path_val:
            self._cancel()
            return
        res = bm.import_audio_to_script(
            bm.ScriptImportRequest(
                source_path=path_val,
                file_path=path_val,
                line_id=self.line.id,
                scene_id=self.scene_id,
                speaker=self.line.speaker,
            )
        )
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        self.controller.record_client_action(
            "AUDIO_IMPORTED",
            res.get("spoken") or f"Áudio importado para {self.line.speaker}",
            {"line_id": self.line.id, "file_path": path_val},
        )
        self.controller._notify_state_change()
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Importação de áudio cancelada.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()


class SfxLibraryFolderDialog(wx.Dialog):
    """Modal para escolher ou alterar o caminho da pasta da Biblioteca de Áudio (SFX / Ambiências / Mídias)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_control: Optional[wx.Window] = None,
        origin_panel: str = "SETTINGS",
        on_done: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Pasta da Biblioteca de Áudio (SFX / Ambiências / Mídias)",
            size=(680, 250),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_control = origin_control
        self.origin_panel = origin_panel
        self.on_done = on_done

        cfg = self.controller.get_sfx_library_config()
        current_path = str(cfg.get("primary_folder") or r"G:\Meu Drive\coisas do thiago\midias")
        total_indexed = int(cfg.get("total_indexed", 0))

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"Caminho da pasta da sua Biblioteca de Áudio ({total_indexed} arquivos indexados atualmente).\n"
                "Digite ou cole o caminho da pasta, ou pressione Tab até Procurar Pasta:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        row_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.path_input = wx.TextCtrl(
            self,
            value=current_path,
            style=wx.TE_PROCESS_ENTER,
            name="Caminho da pasta da biblioteca de áudio",
        )
        btn_browse = wx.Button(self, label="&Procurar Pasta...")
        row_sizer.Add(self.path_input, 1, wx.RIGHT | wx.EXPAND, 8)
        row_sizer.Add(btn_browse, 0)
        sizer.Add(row_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.chk_force_reindex = wx.CheckBox(
            self,
            label="&Reindexar todos os subdiretórios do zero (marque se adicionou novos arquivos na pasta)",
        )
        sizer.Add(self.chk_force_reindex, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_default = wx.Button(self, label="Restaurar &Padrão")
        btn_ok = wx.Button(self, wx.ID_OK, label="&Salvar e Indexar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.Add(btn_default, 0, wx.RIGHT, 8)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.controller.announce(
            f"Configurar pasta da biblioteca de áudio. Pasta atual: {current_path} "
            f"({total_indexed} arquivos indexados). Digite o caminho, use Tab para Procurar Pasta, "
            "Enter para salvar e indexar, ou Escape para cancelar."
        )
        self.controller.record_focus_change("sfx-library-folder-input", self.origin_panel)

        btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        btn_default.Bind(wx.EVT_BUTTON, self._on_reset_default)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallLater(30, self.path_input.SetFocus)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        default_dir = self.path_input.GetValue().strip()
        with wx.DirDialog(
            self,
            "Selecionar pasta da Biblioteca de Áudio (SFX / Mídias)",
            defaultPath=default_dir,
            style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                chosen = dlg.GetPath()
                self.path_input.SetValue(chosen)
                self.controller.announce(f"Pasta selecionada: {chosen}. Pressione Enter para confirmar.")
                wx.CallLater(30, self.path_input.SetFocus)

    def _on_reset_default(self, _event: wx.CommandEvent) -> None:
        from backend.services.sfx_librarian import DEFAULT_USER_SFX_LIBRARY_PATH

        self.path_input.SetValue(DEFAULT_USER_SFX_LIBRARY_PATH)
        self.controller.announce(
            f"Caminho padrão restaurado: {DEFAULT_USER_SFX_LIBRARY_PATH}. Pressione Enter para salvar."
        )
        wx.CallLater(30, self.path_input.SetFocus)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() == self.path_input:
            self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        zone_map = {
            "SFX_LIBRARIAN": "sfx-results-list",
            "SETTINGS": "settings-panel-focus-zone",
            "SCRIPT": "script-timeline-focus-zone",
        }
        self.controller.record_focus_change(
            zone_map.get(self.origin_panel, "settings-panel-focus-zone"),
            self.origin_panel,
        )
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)

    def _submit(self) -> None:
        path_val = self.path_input.GetValue().strip()
        if not path_val:
            self.controller.announce("Informe um caminho válido para a pasta de áudio.")
            return
        force_reindex = bool(self.chk_force_reindex.GetValue())
        self.controller.announce(f"Indexando biblioteca de áudio em '{path_val}', aguarde...")
        res = self.controller.update_sfx_library_folder(
            folder_path=path_val,
            force_reindex=force_reindex,
        )
        if not res.get("ok"):
            return
        if self.on_done:
            self.on_done(res)
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.controller.announce("Configuração da pasta da biblioteca cancelada.")
        self._restore_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
