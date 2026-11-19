# Role: controller
"""Construtor Estruturado de Perfil de Voz em wxPython."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Optional
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.focus_guard import attach_list_typeahead, bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus
from ui_wx.script_text import format_speaker_group_short
from ui_wx.voice_profile import (
    VOICE_PROFILE_SECTIONS, build_default_voice_profile, build_natural_prompt_from_voice_profile,
    build_voice_profile_summary, compute_voice_profile_progress, describe_authority,
    describe_clarity, generate_voice_profile_json, normalize_nfkd, normalize_voice_profile,
)

_LOGGER = logging.getLogger(__name__)


class VoiceProfileBuilderDialog(wx.Dialog):
    """Diálogo Nativo do Construtor de Perfil de Voz (5 Seções + Prompt Automático)."""

    def __init__(
        self, parent: wx.Window, controller: StudioController,
        target_speaker: str = "NARRADOR", initial_profile: Optional[Dict[str, Any]] = None,
        origin_control: Optional[wx.Window] = None,
        on_apply: Optional[Callable[[Dict[str, Any], str, str, str], None]] = None,
        origin_element_id: Optional[str] = None,
        origin_panel: Optional[str] = None,
    ) -> None:
        super().__init__(parent, title=f"Construtor de Perfil de Voz — {target_speaker}", size=(860, 640), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.target_speaker = (target_speaker or "NARRADOR").strip().upper()
        self.origin_control = origin_control
        self.on_apply = on_apply
        self.origin_panel: str = origin_panel or getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self.origin_element_id: str = (
            origin_element_id or getattr(controller, "active_element_id", "script-timeline-focus-zone") or "script-timeline-focus-zone"
        )
        self._close_announce_msg: str = "Construtor de Perfil de Voz fechado."

        self.storage_key = f"echosphere_voice_profile_{self.target_speaker}"
        self.profile_state: Dict[str, Any] = self._load_initial_state(initial_profile)
        self._field_controls: Dict[str, Any] = {}
        self._checklist_options: Dict[str, List[str]] = {}

        self._build_ui()
        self._restore_origin_close = bind_dialog_safe_close(
            self,
            origin_control=self.origin_control,
            origin_element_id=self.origin_element_id,
            controller=self.controller,
            origin_panel=self.origin_panel,
            on_close_cb=lambda: self.controller.announce(self._close_announce_msg) if self._close_announce_msg else None,
        )
        self._sync_controls_from_state()

        prog = compute_voice_profile_progress(self.profile_state)
        self.controller.record_focus_change("voice-profile-search-input", self.origin_panel)
        spk_short = format_speaker_group_short(self.target_speaker)
        self.controller.announce(f"Perfil de Voz de {spk_short}: {prog['answered']} de {prog['total']} categorias ({prog['pct']}%).")
        schedule_safe_focus(self.search_input)

    def _load_initial_state(self, initial_profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if initial_profile and isinstance(initial_profile, dict) and len(initial_profile) > 0:
            return normalize_voice_profile(initial_profile)
        cast = self.controller.project.voice_cast.get(self.target_speaker)
        if cast and getattr(cast, "voice_profile", None):
            vp = getattr(cast, "voice_profile")
            if isinstance(vp, dict) and vp:
                return normalize_voice_profile(vp)
        raw = self.controller.read_draft(self.storage_key)
        if raw:
            try:
                return normalize_voice_profile(json.loads(raw))
            except Exception as exc:
                self.controller.record_client_action("VOICE_PROFILE_DRAFT_ERROR", f"Falha ao ler rascunho de perfil: {exc}")
        return build_default_voice_profile()

    def _save_draft_state(self) -> None:
        try:
            self.controller.write_draft(self.storage_key, json.dumps(self.profile_state, ensure_ascii=False))
        except Exception as exc:
            self.controller.record_client_action("VOICE_PROFILE_DRAFT_SAVE_ERROR", f"Falha ao gravar rascunho de perfil: {exc}")
        prog = compute_voice_profile_progress(self.profile_state)
        res = build_natural_prompt_from_voice_profile(self.profile_state)
        self.lbl_progress.SetLabel(
            f"Progresso: {prog['answered']}/{prog['total']} ({prog['pct']}%) | Prompt gerado ({len(res['prompt'])} chars): {res['prompt'][:110]}..."
        )

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        # Topo: Busca rápida de opções e indicador de progresso
        top_row = wx.BoxSizer(wx.HORIZONTAL)
        lbl_search = wx.StaticText(self, label="&Filtrar opções das listas:")
        self.search_input = wx.TextCtrl(self, name="Filtrar opções do Perfil de Voz")
        top_row.Add(lbl_search, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(self.search_input, 1, wx.EXPAND)
        root_sizer.Add(top_row, 0, wx.ALL | wx.EXPAND, 10)

        self.lbl_progress = wx.StaticText(self, label="Progresso do Perfil:")
        root_sizer.Add(self.lbl_progress, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        # Notebook com as 5 seções
        self.notebook = wx.Notebook(self, name="Seções do Perfil de Voz")
        for sec in VOICE_PROFILE_SECTIONS:
            page = wx.ScrolledWindow(self.notebook, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
            page.SetScrollRate(0, 15)
            page_sizer = wx.BoxSizer(wx.VERTICAL)

            for field in sec["fields"]:
                fid = field["id"]
                ftype = field["type"]
                flabel = field["label"]

                lbl = wx.StaticText(page, label=f"{flabel}:")
                page_sizer.Add(lbl, 0, wx.TOP | wx.LEFT | wx.RIGHT, 8)

                if ftype == "slider":
                    slider = wx.Slider(
                        page,
                        value=int(field.get("defaultValue", 50)),
                        minValue=int(field.get("min", 0)),
                        maxValue=int(field.get("max", 100)),
                        style=wx.SL_HORIZONTAL | wx.SL_VALUE_LABEL,
                        name=flabel,
                    )
                    slider.Bind(wx.EVT_SLIDER, lambda evt, f_id=fid, f_lbl=flabel: self._on_slider_change(f_id, f_lbl, evt))
                    page_sizer.Add(slider, 0, wx.ALL | wx.EXPAND, 6)
                    self._field_controls[fid] = slider

                elif ftype in ("radio", "combobox"):
                    opts = [""] + list(field.get("options", []))
                    choice = wx.Choice(page, choices=opts, name=flabel)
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

            page.SetSizer(page_sizer)
            self.notebook.AddPage(page, f"{sec['icon']}. {sec['title']}")

        root_sizer.Add(self.notebook, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        # Barra de botões de ação
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_apply = wx.Button(self, wx.ID_OK, label="&Aplicar no Voice Design (Ctrl+Enter)")
        self.btn_summary = wx.Button(self, label="Ver &Resumo")
        self.btn_json = wx.Button(self, label="Ver &JSON")
        self.btn_import = wx.Button(self, label="&Importar JSON")
        self.btn_clear = wx.Button(self, label="&Limpar Tudo")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")

        btn_row.Add(self.btn_apply, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_summary, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_json, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_import, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_clear, 0, wx.RIGHT, 6)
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

    def _sync_controls_from_state(self) -> None:
        for sec in VOICE_PROFILE_SECTIONS:
            for field in sec["fields"]:
                fid = field["id"]
                ftype = field["type"]
                ctrl = self._field_controls.get(fid)
                if ctrl is None:
                    continue
                val = self.profile_state.get(fid)
                if ftype == "slider":
                    ctrl.SetValue(int(val if isinstance(val, (int, float)) else field.get("defaultValue", 50)))
                elif ftype in ("radio", "combobox"):
                    s_val = str(val or "")
                    idx = ctrl.FindString(s_val)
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
            if is_auto_repeat(event):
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

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_apply", None):
                event.Skip(); return
            if event.ControlDown():
                if not rep:
                    self.apply_profile_and_close()
                return
        event.Skip()

    def apply_profile_and_close(self) -> None:
        res = build_natural_prompt_from_voice_profile(self.profile_state)
        bm.update_voice_profile(bm.ElevenLabsVoiceProfileUpdateRequest(speaker=self.target_speaker, profile=self.profile_state, active_panel="VOICE_EXPLORER"))
        if self.on_apply:
            self.on_apply(self.profile_state, res["prompt"], res["inferredGender"], res["inferredAge"])
        self._close_announce_msg = f"Perfil de voz aplicado para {self.target_speaker}. Prompt em inglês preenchido ({len(res['prompt'])} caracteres)."
        self._restore_origin_close()
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def _cancel(self) -> None:
        self._close_announce_msg = "Construtor de Perfil de Voz fechado."
        self._restore_origin_close()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
