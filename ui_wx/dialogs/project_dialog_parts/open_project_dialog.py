# Role: controller
"""Modal Ctrl+O para pesquisar e abrir projetos salvos."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)
from ui_wx.focus_guard import allow_tab_in_char
from ui_wx.voice_profile import normalize_nfkd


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
            style=wx.LB_SINGLE | wx.LB_NEEDED_SB | wx.WANTS_CHARS,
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
        self.listbox.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.listbox.Bind(wx.EVT_LISTBOX, self._on_list_select)
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._confirm())
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.search_input)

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
        code, ctrl, alt = event.GetKeyCode(), event.ControlDown(), event.AltDown()
        if not alt and not ctrl and code == wx.WXK_DOWN and self.filtered_projects:
            self.selected_idx = (self.selected_idx + 1) % len(self.filtered_projects)
            self.listbox.SetSelection(self.selected_idx)
            self._announce_current()
            return
        if not alt and not ctrl and code == wx.WXK_UP and self.filtered_projects:
            self.selected_idx = (self.selected_idx - 1 + len(self.filtered_projects)) % len(self.filtered_projects)
            self.listbox.SetSelection(self.selected_idx)
            self._announce_current()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), check_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused.GetId() != wx.ID_OK):
                event.Skip()
                return
            if not is_rep:
                self._confirm()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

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
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce("Janela de abrir projeto fechada.")
