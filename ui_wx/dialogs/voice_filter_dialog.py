# Role: controller
"""Diálogo Unificado de Filtros Rápidos e Ordenação (`F2`) com 5 listas de parada única de Tab."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple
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
from ui_wx.controller import StudioController
from ui_wx.focus_guard import attach_list_typeahead, is_auto_repeat, safe_focus, schedule_safe_focus


class VoiceFilterDialog(wx.Dialog):
    """Menu Unificado de Filtros Rápidos e Ordenação (`F2`) com 5 listas de parada única de Tab."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        tab_code: str,
        gender_idx: int,
        age_idx: int,
        lang_idx: int,
        cat_idx: int,
        default_lang_idx: int,
        sort_idx: int = 0,
        origin_control: Optional[wx.Window] = None,
        on_apply: Optional[Callable[..., None]] = None,
    ) -> None:
        tab_label = "Minhas Vozes Salvas" if tab_code == "MY_VOICES" else "Biblioteca da Comunidade"
        super().__init__(
            parent,
            title=f"Filtros Rápidos e Ordenação de Vozes (F2) — {tab_label}",
            size=(920, 430),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.tab_code = tab_code
        self.gender_idx = max(0, min(len(GENDER_FILTERS) - 1, gender_idx))
        self.age_idx = max(0, min(len(AGE_FILTERS) - 1, age_idx))
        self.lang_idx = max(0, min(len(LANGUAGE_FILTERS) - 1, lang_idx))
        self.cat_options = CATEGORY_FILTERS if tab_code == "MY_VOICES" else COMMUNITY_CATEGORY_FILTERS
        self.cat_title = "Origem da Voz" if tab_code == "MY_VOICES" else "Estilo / Uso"
        self.cat_idx = max(0, min(len(self.cat_options) - 1, cat_idx))
        self.sort_options = MY_VOICE_SORT_OPTIONS if tab_code == "MY_VOICES" else COMMUNITY_VOICE_SORT_OPTIONS
        self.sort_idx = max(0, min(len(self.sort_options) - 1, sort_idx))
        self.default_lang_idx = default_lang_idx
        self.origin_control = origin_control
        self.on_apply = on_apply
        self._origin_panel = getattr(controller, "active_panel", "VOICE_EXPLORER") or "VOICE_EXPLORER"
        self._origin_element_id = getattr(controller, "active_element_id", "voice-catalog-list") or "voice-catalog-list"
        self._closed_handled = False

        self._build_ui()
        self.controller.record_focus_change("voice-filter-dialog", "VOICE_EXPLORER")
        self.controller.record_client_action(
            "VOICE_FILTER_DIALOG_OPENED",
            f"Menu Unificado de Filtros Rápidos (F2) aberto em {tab_code}",
            {"tab": tab_code},
        )
        g_lbl = GENDER_FILTERS[self.gender_idx]["label"]
        a_lbl = AGE_FILTERS[self.age_idx]["label"]
        l_lbl = LANGUAGE_FILTERS[self.lang_idx]["label"]
        c_lbl = self.cat_options[self.cat_idx]["label"]
        s_lbl = self.sort_options[self.sort_idx]["label"]
        self.controller.announce(
            f"Filtros Rápidos e Ordenação ({tab_label}). "
            f"Gênero: {g_lbl}. Idade: {a_lbl}. Idioma: {l_lbl}. {self.cat_title}: {c_lbl}. Ordenação: {s_lbl}. "
            "Use Setas Cima/Baixo para escolher, Tab para mudar de categoria, Enter para aplicar ou F3 para limpar tudo."
        )
        schedule_safe_focus(self.gender_listbox)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        lbl_help = wx.StaticText(
            self,
            label=(
                "Use Setas Cima/Baixo na lista focada | "
                "Tab / Shift+Tab alterna entre as 5 listas (Gênero, Idade, Idioma, Origem e Ordenação) | "
                "Enter aplica | F3 limpa filtros | Escape cancela"
            ),
        )
        root.Add(lbl_help, 0, wx.ALL | wx.EXPAND, 8)

        grid = wx.BoxSizer(wx.HORIZONTAL)
        col_specs = [
            ("1. &Gênero:", "Filtro de Gênero", GENDER_FILTERS, self.gender_idx, "gender_listbox"),
            ("2. &Idade:", "Filtro de Idade", AGE_FILTERS, self.age_idx, "age_listbox"),
            ("3. I&dioma / Sotaque:", "Filtro de Idioma", LANGUAGE_FILTERS, self.lang_idx, "lang_listbox"),
            (f"4. &{self.cat_title}:", f"Filtro de {self.cat_title}", self.cat_options, self.cat_idx, "cat_listbox"),
            ("5. &Ordenar por:", "Ordenação dos Resultados", self.sort_options, self.sort_idx, "sort_listbox"),
        ]
        for idx, (lbl_txt, ctrl_name, opts, sel_i, attr_name) in enumerate(col_specs):
            col = wx.BoxSizer(wx.VERTICAL)
            col.Add(wx.StaticText(self, label=lbl_txt), 0, wx.BOTTOM, 4)
            lb = wx.ListBox(
                self,
                choices=[o["label"] for o in opts],
                style=wx.LB_SINGLE | wx.WANTS_CHARS,
                name=ctrl_name,
            )
            lb.SetSelection(sel_i)
            setattr(self, attr_name, lb)
            col.Add(lb, 1, wx.EXPAND)
            grid.Add(col, 1, (wx.RIGHT | wx.EXPAND) if idx < len(col_specs) - 1 else wx.EXPAND, 6)

        root.Add(grid, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        footer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_reset = wx.Button(self, label="&Limpar Filtros (F3)")
        self.btn_apply = wx.Button(self, wx.ID_OK, label="&Aplicar (Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        footer.Add(self.btn_reset, 0, wx.RIGHT, 8)
        footer.AddStretchSpacer(1)
        footer.Add(self.btn_apply, 0, wx.RIGHT, 6)
        footer.Add(self.btn_cancel, 0)
        root.Add(footer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.SetSizer(root)
        self.CentreOnParent()

        self.filter_lists: List[Tuple[wx.ListBox, str, List[Dict[str, str]]]] = [
            (self.gender_listbox, "Gênero", GENDER_FILTERS),
            (self.age_listbox, "Idade", AGE_FILTERS),
            (self.lang_listbox, "Idioma", LANGUAGE_FILTERS),
            (self.cat_listbox, self.cat_title, self.cat_options),
            (self.sort_listbox, "Ordenação", self.sort_options),
        ]
        for lb, title, opts in self.filter_lists:
            attach_list_typeahead(lb, controller=self.controller, title=title)
            lb.Bind(wx.EVT_KEY_DOWN, lambda evt, b=lb, t=title, o=opts: self._on_list_key_down(evt, b, t, o))

        self.btn_reset.Bind(wx.EVT_BUTTON, lambda _e: self._reset_and_apply())
        self.btn_apply.Bind(wx.EVT_BUTTON, lambda _e: self._apply_and_close())
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_list_key_down(
        self, event: wx.KeyEvent, listbox: wx.ListBox, title: str, options: List[Dict[str, str]],
    ) -> None:
        code, shift = event.GetKeyCode(), event.ShiftDown()
        count, cur = len(options), max(0, listbox.GetSelection())
        nav_map = {
            wx.WXK_DOWN: min(count - 1, cur + 1),
            wx.WXK_UP: max(0, cur - 1),
            wx.WXK_PAGEDOWN: min(count - 1, cur + 5),
            wx.WXK_PAGEUP: max(0, cur - 5),
            wx.WXK_HOME: 0,
            wx.WXK_END: count - 1,
        }
        if code in nav_map and not event.ControlDown() and not event.AltDown() and count > 0:
            nxt = nav_map[code]
            listbox.SetSelection(nxt)
            self.controller.announce(f"{title}: {options[nxt]['label']} ({nxt + 1} de {count}).")
            return
        if code == wx.WXK_TAB:
            idx = next((i for i, (b, _, _) in enumerate(self.filter_lists) if b == listbox), 0)
            if (shift and idx == 0) or (not shift and idx == len(self.filter_lists) - 1):
                event.Skip()
                return
            next_idx = idx + (-1 if shift else 1)
            next_lb, next_title, next_opts = self.filter_lists[next_idx]
            sel = max(0, next_lb.GetSelection())
            safe_focus(next_lb)
            self.controller.announce(f"Filtro {next_idx + 1} de {len(self.filter_lists)} — {next_title}: {next_opts[sel]['label']} ({sel + 1} de {len(next_opts)}).")
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE) and not event.AltDown() and not event.ControlDown():
            if not is_auto_repeat(event):
                self._apply_and_close()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not rep:
                self._cancel()
            return
        if code == wx.WXK_F3:
            if not rep:
                self._reset_and_apply()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown() and not event.ControlDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_apply", None):
                event.Skip()
                return
            if not rep:
                self._apply_and_close()
            return
        event.Skip()

    def _reset_and_apply(self) -> None:
        self.gender_listbox.SetSelection(0)
        self.age_listbox.SetSelection(0)
        self.lang_listbox.SetSelection(self.default_lang_idx)
        self.cat_listbox.SetSelection(0)
        self.sort_listbox.SetSelection(0)
        self._apply_and_close()

    def _finalize_close(self) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        self.controller.record_focus_change(self._origin_element_id, self._origin_panel)
        schedule_safe_focus(self.origin_control)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close()
        event.Skip()

    def _apply_and_close(self) -> None:
        g_idx, a_idx = max(0, self.gender_listbox.GetSelection()), max(0, self.age_listbox.GetSelection())
        l_idx, c_idx = max(0, self.lang_listbox.GetSelection()), max(0, self.cat_listbox.GetSelection())
        s_idx = max(0, self.sort_listbox.GetSelection())
        self._finalize_close()
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        if self.on_apply:
            try:
                self.on_apply(g_idx, a_idx, l_idx, c_idx, s_idx)
            except TypeError:
                self.on_apply(g_idx, a_idx, l_idx, c_idx)

    def _cancel(self) -> None:
        self._finalize_close()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
