# Role: controller
"""Controles de UI e manipuladores de interação do Construtor de Perfil de Voz."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, Dict, List
import wx

from ui_wx.focus_guard import attach_list_typeahead, is_auto_repeat
from ui_wx.voice_profile import (
    VOICE_PROFILE_SECTIONS,
    build_default_voice_profile,
    build_voice_profile_summary,
    describe_authority,
    describe_clarity,
    generate_voice_profile_json,
    normalize_nfkd,
    normalize_voice_profile,
)

_LOGGER = logging.getLogger(__name__)


def _facade_is_auto_repeat(event: Any) -> bool:
    mod = sys.modules.get("ui_wx.dialogs.voice_profile_dialog")
    fn = getattr(mod, "is_auto_repeat", is_auto_repeat) if mod is not None else is_auto_repeat
    return bool(fn(event))


class VoiceProfileControlsMixin:
    """Mixin com construção de widgets, filtragem e diálogos auxiliares do Perfil de Voz."""

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)
        top_row = wx.BoxSizer(wx.HORIZONTAL)
        lbl_search = wx.StaticText(self, label="&Filtrar opções das listas:")
        self.search_input = wx.TextCtrl(self, name="Filtrar opções do Perfil de Voz")
        top_row.Add(lbl_search, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(self.search_input, 1, wx.EXPAND)
        root_sizer.Add(top_row, 0, wx.ALL | wx.EXPAND, 10)

        self.lbl_progress = wx.StaticText(self, label="Progresso do Perfil:")
        root_sizer.Add(self.lbl_progress, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.notebook = wx.Notebook(self, name="Seções do Perfil de Voz")
        for sec in VOICE_PROFILE_SECTIONS:
            page = wx.ScrolledWindow(self.notebook, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
            page.SetScrollRate(0, 15)
            page_sizer = wx.BoxSizer(wx.VERTICAL)
            self._build_section_fields(page, page_sizer, sec["fields"])
            page.SetSizer(page_sizer)
            self.notebook.AddPage(page, f"{sec['icon']}. {sec['title']}")
        root_sizer.Add(self.notebook, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_apply = wx.Button(self, wx.ID_OK, label="&Aplicar no Voice Design (Ctrl+Enter)")
        self.btn_summary = wx.Button(self, label="Ver &Resumo")
        self.btn_json = wx.Button(self, label="Ver &JSON")
        self.btn_import = wx.Button(self, label="&Importar JSON")
        self.btn_clear = wx.Button(self, label="&Limpar Tudo")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        for btn in (self.btn_apply, self.btn_summary, self.btn_json, self.btn_import, self.btn_clear):
            btn_row.Add(btn, 0, wx.RIGHT, 6)
        btn_row.AddStretchSpacer(1)
        btn_row.Add(self.btn_close, 0)
        root_sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(root_sizer)
        self.CentreOnParent()
        self.search_input.Bind(wx.EVT_TEXT, self._on_filter_change)
        self.btn_apply.Bind(wx.EVT_BUTTON, lambda _e: self.apply_profile_and_close())
        self.btn_summary.Bind(wx.EVT_BUTTON, lambda _e: self._show_summary_dialog())
        self.btn_json.Bind(wx.EVT_BUTTON, lambda _e: self._show_json_dialog())
        self.btn_import.Bind(wx.EVT_BUTTON, lambda _e: self._show_import_dialog())
        self.btn_clear.Bind(wx.EVT_BUTTON, lambda _e: self._clear_all())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _build_section_fields(self, page: wx.Window, page_sizer: wx.BoxSizer, fields: List[Dict[str, Any]]) -> None:
        for field in fields:
            fid, ftype, flabel = field["id"], field["type"], field["label"]
            page_sizer.Add(wx.StaticText(page, label=f"{flabel}:"), 0, wx.TOP | wx.LEFT | wx.RIGHT, 8)
            if ftype == "slider":
                slider = wx.Slider(page, value=int(field.get("defaultValue", 50)), minValue=int(field.get("min", 0)), maxValue=int(field.get("max", 100)), style=wx.SL_HORIZONTAL | wx.SL_VALUE_LABEL, name=flabel)
                slider.Bind(wx.EVT_SLIDER, lambda evt, f_id=fid, f_lbl=flabel: self._on_slider_change(f_id, f_lbl, evt))
                page_sizer.Add(slider, 0, wx.ALL | wx.EXPAND, 6)
                self._field_controls[fid] = slider
            elif ftype in ("radio", "combobox"):
                choice = wx.Choice(page, choices=[""] + list(field.get("options", [])), name=flabel)
                choice.Bind(wx.EVT_CHOICE, lambda evt, f_id=fid, f_lbl=flabel: self._on_choice_change(f_id, f_lbl, evt))
                page_sizer.Add(choice, 0, wx.ALL | wx.EXPAND, 6)
                self._field_controls[fid] = choice
            elif ftype == "checkbox":
                opts = list(field.get("options", []))
                self._checklist_options[fid] = opts
                clb = wx.CheckListBox(page, choices=opts, size=(-1, 140), name=flabel)
                clb.Bind(wx.EVT_CHECKLISTBOX, lambda evt, f_id=fid, f_lbl=flabel: self._on_checklistbox_toggle(f_id, f_lbl, evt))
                clb.Bind(wx.EVT_KEY_DOWN, lambda evt, f_id=fid, f_lbl=flabel: self._on_checklistbox_key(f_id, f_lbl, evt))
                attach_list_typeahead(clb, controller=self.controller, title=flabel)
                page_sizer.Add(clb, 0, wx.ALL | wx.EXPAND, 6)
                self._field_controls[fid] = clb
            elif ftype == "textarea":
                txt = wx.TextCtrl(page, style=wx.TE_MULTILINE, size=(-1, 100), name=flabel)
                txt.Bind(wx.EVT_TEXT, lambda evt, f_id=fid: self._on_textarea_change(f_id, evt))
                page_sizer.Add(txt, 1, wx.ALL | wx.EXPAND, 6)
                self._field_controls[fid] = txt

    def _sync_controls_from_state(self) -> None:
        for sec in VOICE_PROFILE_SECTIONS:
            for field in sec["fields"]:
                fid, ftype = field["id"], field["type"]
                ctrl = self._field_controls.get(fid)
                if ctrl is None:
                    continue
                val = self.profile_state.get(fid)
                if ftype == "slider":
                    ctrl.SetValue(int(val if isinstance(val, (int, float)) else field.get("defaultValue", 50)))
                elif ftype in ("radio", "combobox"):
                    idx = ctrl.FindString(str(val or ""))
                    ctrl.SetSelection(idx if idx != wx.NOT_FOUND else 0)
                elif ftype == "checkbox":
                    selected_set = set(val if isinstance(val, list) else [])
                    for i in range(ctrl.GetCount()):
                        ctrl.Check(i, ctrl.GetString(i) in selected_set)
                elif ftype == "textarea":
                    ctrl.ChangeValue(str(val or ""))
        self._save_draft_state()

    def _on_filter_change(self, _event: wx.CommandEvent) -> None:
        q = normalize_nfkd(self.search_input.GetValue())
        total_matches = 0
        for fid, full_opts in self._checklist_options.items():
            ctrl: wx.CheckListBox = self._field_controls[fid]
            filtered = [o for o in full_opts if not q or q in normalize_nfkd(o)]
            total_matches += len(filtered)
            selected_set = set(self.profile_state.get(fid) or [])
            ctrl.Freeze()
            try:
                ctrl.Clear()
                if filtered:
                    ctrl.AppendItems(filtered)
                    for i, opt_str in enumerate(filtered):
                        ctrl.Check(i, opt_str in selected_set)
            finally:
                ctrl.Thaw()
        if q:
            self.controller.announce(f"Filtro '{self.search_input.GetValue()}': {total_matches} opções visíveis.")

    def _on_slider_change(self, fid: str, flabel: str, event: wx.CommandEvent) -> None:
        val = int(event.GetInt())
        self.profile_state[fid] = val
        self._save_draft_state()
        if fid == "idade":
            self.controller.announce(f"{flabel}: {val} anos.")
        elif fid == "clareza":
            self.controller.announce(f"{flabel}: {val}% ({describe_clarity(val)}).")
        elif fid == "autoridade":
            self.controller.announce(f"{flabel}: {val}% ({describe_authority(val)}).")

    def _on_choice_change(self, fid: str, flabel: str, event: wx.CommandEvent) -> None:
        val = event.GetString()
        self.profile_state[fid] = val
        self._save_draft_state()
        self.controller.announce(f"{flabel}: {val or 'Nenhuma selecionada'}.")

    def _sync_checklist_state(self, fid: str, opt: str, checked: bool) -> None:
        cur_list: List[str] = list(self.profile_state.get(fid) or [])
        if checked and opt not in cur_list:
            cur_list.append(opt)
        elif not checked and opt in cur_list:
            cur_list.remove(opt)
        self.profile_state[fid] = cur_list
        self._save_draft_state()

    def _on_checklistbox_toggle(self, fid: str, flabel: str, event: wx.CommandEvent) -> None:
        ctrl: wx.CheckListBox = self._field_controls[fid]
        idx = event.GetInt()
        if idx != wx.NOT_FOUND and idx < ctrl.GetCount():
            self._sync_checklist_state(fid, ctrl.GetString(idx), ctrl.IsChecked(idx))

    def _on_checklistbox_key(self, fid: str, flabel: str, event: wx.KeyEvent) -> None:
        ctrl: wx.CheckListBox = self._field_controls[fid]
        if event.GetKeyCode() == wx.WXK_SPACE and not event.ControlDown() and not event.AltDown():
            if _facade_is_auto_repeat(event):
                return
            sel = ctrl.GetSelection()
            if sel != wx.NOT_FOUND:
                new_state = not ctrl.IsChecked(sel)
                ctrl.Check(sel, new_state)
                opt = ctrl.GetString(sel)
                self._sync_checklist_state(fid, opt, new_state)
                self.controller.announce(f"{opt}: {'marcado' if new_state else 'desmarcado'}.")
            return
        event.Skip()

    def _on_textarea_change(self, fid: str, event: wx.CommandEvent) -> None:
        self.profile_state[fid] = event.GetString()
        self._save_draft_state()

    def _show_summary_dialog(self) -> None:
        summary = build_voice_profile_summary(self.profile_state)
        self.controller.announce("Resumo do perfil de voz gerado.")
        with wx.MessageDialog(self, summary, "Resumo do Perfil de Voz", wx.OK | wx.ICON_INFORMATION) as dlg:
            dlg.ShowModal()

    def _show_json_dialog(self) -> None:
        json_str = json.dumps(generate_voice_profile_json(self.profile_state), ensure_ascii=False, indent=2)
        self.controller.announce("JSON do perfil de voz gerado.")
        with wx.MessageDialog(self, json_str, "JSON do Perfil de Voz", wx.OK | wx.ICON_INFORMATION) as dlg:
            dlg.ShowModal()

    def _show_import_dialog(self) -> None:
        with wx.TextEntryDialog(self, "Cole o JSON do Perfil de Voz abaixo e pressione OK para importar:", "Importar Perfil de Voz (JSON)", "", style=wx.TE_MULTILINE | wx.OK | wx.CANCEL) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                try:
                    self.profile_state = normalize_voice_profile(json.loads(dlg.GetValue().strip()))
                    self._sync_controls_from_state()
                    self.controller.announce("Perfil de voz importado com sucesso.")
                except Exception as exc:
                    _LOGGER.debug("Erro ao importar JSON do perfil de voz: %s", exc)
                    self.controller.announce("Erro: JSON inválido ao importar perfil de voz.")

    def _clear_all(self) -> None:
        self.profile_state = build_default_voice_profile()
        self._sync_controls_from_state()
        self.controller.announce("Todos os campos do Perfil de Voz foram restaurados para o padrão.")
