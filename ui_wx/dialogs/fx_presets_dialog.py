# Role: controller
"""Diálogo gerenciador de Presets de Cadeia de Efeitos (FX Chain)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional
import wx

from backend.main import (
    VstPresetApplyRequest, VstPresetDeleteRequest, VstPresetSaveRequest,
    apply_vst_chain_preset, delete_vst_chain_preset, list_vst_chain_presets, save_vst_chain_preset,
)
from backend.models.project import StemLayer
from ui_wx.focus_guard import schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class FxChainPresetsDialog(wx.Dialog):
    """Gerenciador de Presets de Cadeia de Efeitos (Tecla P / Shift+P no Rack VST Alt+4)."""

    def __init__(
        self, parent: wx.Window, controller: StudioController, layer: StemLayer,
        origin_element_id: str = "vst-rack-focus-zone", origin_control: Optional[wx.Window] = None,
        focus_save_input: bool = False, target_type: Optional[str] = None,
        target_id: Optional[str] = None, line_ids: Optional[List[str]] = None,
    ) -> None:
        bus = controller.project.stems.get(layer)
        bus_name = bus.name if bus else layer.value
        title_target = f"Presets de Cadeia de Efeitos (FX Chain) — {target_id or bus_name}" if target_type else f"Presets de Cadeia de Efeitos (FX Chain) — {bus_name}"
        super().__init__(parent, title=title_target, size=(780, 460), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.ctrl, self.layer = controller, layer
        self.target_type, self.target_id, self.line_ids = target_type, target_id, line_ids
        self.origin_element_id, self.origin_control = origin_element_id, origin_control
        self.focus_save_input = focus_save_input
        self.presets: List[Dict[str, Any]] = []
        self.selected_index: int = 0
        self.applied_spoken: Optional[str] = None
        self._origin_restored = False

        self._build_ui()
        self.refresh_presets()
        self.CentreOnParent()

        self.ctrl.record_telemetry("FOCUS_CHANGE", f"Diálogo de Presets de Cadeia FX aberto ({len(self.presets)} presets)", active_element_id="fx-presets-list")
        first_p = self._current_preset()
        first_txt = f" 1 de {len(self.presets)}: {first_p.get('name')}." if first_p else ""
        self.ctrl.announce(f"Presets de Cadeia de Efeitos ({len(self.presets)} disponíveis).{first_txt}", assertive=False)
        schedule_safe_focus(self.txt_name if (self.focus_save_input and self.txt_name) else self.list_ctrl)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Escolha um preset de cadeia para aplicar na camada atual ou salve sua cadeia personalizada:"), 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
        self.list_ctrl.SetName("Lista de Presets de Cadeia de Efeitos")
        for col_i, (col_lbl, col_w) in enumerate((("#", 40), ("Nome do Preset", 270), ("Tipo", 85), ("Qtd. Plugins", 95), ("Descrição", 240))):
            self.list_ctrl.InsertColumn(col_i, col_lbl, width=col_w)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_list_char)
        root.Add(self.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)

        save_row = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_name = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.txt_name.SetName("Nome para salvar a cadeia de efeitos atual")
        self.txt_name.Bind(wx.EVT_TEXT_ENTER, lambda _e: self._save_current_chain())
        self.btn_save = wx.Button(self, wx.ID_ANY, "&Salvar Cadeia Atual (Ctrl+S)")
        self.btn_save.Bind(wx.EVT_BUTTON, lambda _e: self._save_current_chain())
        save_row.Add(wx.StaticText(self, label="&Nome para salvar cadeia atual:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        save_row.Add(self.txt_name, 1, wx.RIGHT | wx.EXPAND, 6)
        save_row.Add(self.btn_save, 0)
        root.Add(save_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_apply = wx.Button(self, wx.ID_ANY, "&Aplicar Preset (Enter)")
        self.btn_delete = wx.Button(self, wx.ID_ANY, "E&xcluir Preset (Del)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")
        self.btn_apply.Bind(wx.EVT_BUTTON, lambda _e: self._apply_selected_and_close())
        self.btn_delete.Bind(wx.EVT_BUTTON, lambda _e: self._delete_selected())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_cancel())
        for btn in (self.btn_apply, self.btn_delete):
            btn_row.Add(btn, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_close, 0)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)

    def refresh_presets(self) -> None:
        self.presets = list(list_vst_chain_presets().get("presets", []))
        self.list_ctrl.Freeze()
        try:
            reuse = self.list_ctrl.GetItemCount() == len(self.presets)
            if not reuse:
                self.list_ctrl.DeleteAllItems()
            for idx, p in enumerate(self.presets):
                row = idx if reuse else self.list_ctrl.InsertItem(idx, str(idx + 1))
                vals = (str(idx + 1), p.get("name", ""), "Fábrica" if p.get("factory") else "Usuário", f"{len(p.get('plugins', []))} plugins", p.get("description", ""))
                for ci, val in enumerate(vals):
                    if reuse or ci > 0:
                        self.list_ctrl.SetItem(row, ci, val)
            if self.presets:
                self.selected_index = max(0, min(self.selected_index, len(self.presets) - 1))
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
        finally:
            self.list_ctrl.Thaw()

    def _current_preset(self) -> Optional[Dict[str, Any]]:
        return self.presets[max(0, min(self.selected_index, len(self.presets) - 1))] if self.presets else None

    def _announce_current(self) -> None:
        p = self._current_preset()
        if p:
            kind_tag = "" if p.get("factory") else " [Usuário]"
            self.ctrl.announce(f"{self.selected_index + 1} de {len(self.presets)}: {p.get('name')}{kind_tag}.", assertive=True)

    def _announce_current_details(self) -> None:
        p = self._current_preset()
        if p:
            kind = "Preset de Fábrica" if p.get("factory") else "Preset do Usuário"
            self.ctrl.announce(f"{self.selected_index + 1} de {len(self.presets)}: {p.get('name')} ({kind}, {len(p.get('plugins', []))} plugins) — {p.get('description', '')}", assertive=True)

    def _on_list_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, ctrl, is_rep = event.GetKeyCode(), event.ControlDown(), event.IsAutoRepeat()
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._close_cancel()
            return
        if ctrl and code == ord("S"):
            if not is_rep:
                self._save_current_chain()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not event.AltDown():
            focused = wx.Window.FindFocus()
            if focused is self.txt_name:
                if not is_rep:
                    self._save_current_chain()
                return
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not self.btn_apply):
                event.Skip()
                return
            if not is_rep:
                self._apply_selected_and_close()
            return
        event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), event.IsAutoRepeat()
        alt, ctrl = event.AltDown(), event.ControlDown()
        if alt or ctrl:
            event.Skip(); return
        if is_rep and code in (wx.WXK_CONTROL, wx.WXK_SHIFT, wx.WXK_ALT, wx.WXK_DELETE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, ord("H")):
            return
        if code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_HOME, wx.WXK_END):
            if self.presets:
                n = len(self.presets)
                if code == wx.WXK_DOWN: self.selected_index = (self.selected_index + 1) % n
                elif code == wx.WXK_UP: self.selected_index = (self.selected_index - 1) % n
                elif code == wx.WXK_HOME: self.selected_index = 0
                else: self.selected_index = n - 1
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
                self._announce_current()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._apply_selected_and_close(); return
        if code == wx.WXK_DELETE:
            self._delete_selected(); return
        if code == ord("H"):
            self._announce_current_details(); return
        event.Skip()

    def _save_current_chain(self) -> None:
        name = (self.txt_name.GetValue() or "").strip()
        if not name:
            bus = self.ctrl.project.stems.get(self.layer)
            name = f"Cadeia {bus.name if bus else self.layer.value} ({len(self.presets) + 1})"
        res = save_vst_chain_preset(VstPresetSaveRequest(name=name, layer=self.layer, target_type=self.target_type, target_id=self.target_id, active_panel="VST_RACK"))
        if res.get("ok"):
            self.txt_name.SetValue("")
            self.refresh_presets()
            self.selected_index = max(0, len(self.presets) - 1)
            self.refresh_presets()
        self.ctrl.announce(res.get("spoken", "Preset salvo."), assertive=True)

    def _delete_selected(self) -> None:
        p = self._current_preset()
        if not p:
            return
        res = delete_vst_chain_preset(VstPresetDeleteRequest(preset_id=p["id"], active_panel="VST_RACK"))
        self.refresh_presets()
        self.ctrl.announce(res.get("spoken", "Preset removido."), assertive=True)

    def _apply_selected_and_close(self) -> None:
        p = self._current_preset()
        if not p:
            self._close_cancel()
            return
        res = apply_vst_chain_preset(VstPresetApplyRequest(
            preset_id=p["id"], layer=self.layer, target_type=self.target_type,
            target_id=self.target_id, line_ids=self.line_ids, replace_existing=True, active_panel="VST_RACK",
        ))
        self.applied_spoken = res.get("spoken", "Preset aplicado.")
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin()

    def _close_cancel(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin()
        self.ctrl.announce("Presets de cadeia fechado.", assertive=True)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin()
        event.Skip()

    def _restore_origin(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        self.ctrl.record_telemetry("FOCUS_CHANGE", "Diálogo de Presets FX fechado; foco restaurado ao Rack VST", active_element_id=self.origin_element_id)
        schedule_safe_focus(self.origin_control)
