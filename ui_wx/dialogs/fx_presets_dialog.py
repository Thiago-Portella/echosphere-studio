# Role: controller
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional
import wx

from backend.main import (
    VstPresetApplyRequest,
    VstPresetDeleteRequest,
    VstPresetSaveRequest,
    apply_vst_chain_preset,
    delete_vst_chain_preset,
    list_vst_chain_presets,
    save_vst_chain_preset,
)
from backend.models.project import StemLayer
from ui_wx.focus_guard import safe_focus, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class FxChainPresetsDialog(wx.Dialog):
    """
    Gerenciador de Presets de Cadeia de Efeitos (Tecla P / Shift+P no Rack VST Alt+4):
    - Setas Cima/Baixo: navega pelos presets de fábrica e do usuário
    - Enter: aplica o preset selecionado na camada ativa e fecha
    - Ctrl+S (ou botão Salvar): salva a cadeia atual da camada como um novo preset reutilizável
    - Delete: exclui um preset salvo pelo usuário
    - Escape: fecha e devolve o foco ao Rack VST após 30ms
    """

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        layer: StemLayer,
        origin_element_id: str = "vst-rack-focus-zone",
        origin_control: Optional[wx.Window] = None,
        focus_save_input: bool = False,
        target_type: Optional[str] = None,
        target_id: Optional[str] = None,
    ) -> None:
        bus = controller.project.stems.get(layer)
        bus_name = bus.name if bus else layer.value
        title_target = f"Presets de Cadeia de Efeitos (FX Chain) — {target_id or bus_name}" if target_type else f"Presets de Cadeia de Efeitos (FX Chain) — {bus_name}"
        super().__init__(
            parent,
            title=title_target,
            size=(780, 460),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.layer = layer
        self.target_type = target_type
        self.target_id = target_id
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.focus_save_input = focus_save_input
        self.presets: List[Dict[str, Any]] = []
        self.selected_index: int = 0
        self.applied_spoken: Optional[str] = None

        self._build_ui()
        self.refresh_presets()
        self.CentreOnParent()

        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Diálogo de Presets de Cadeia FX aberto ({len(self.presets)} presets)",
            active_element_id="fx-presets-list",
        )
        self.ctrl.announce(
            f"Presets de Cadeia de Efeitos ({len(self.presets)} disponíveis). "
            f"Setas navegam, Enter aplica na camada, Ctrl+S salva a cadeia atual como novo preset, Delete exclui preset do usuário.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_name if (self.focus_save_input and self.txt_name) else self.list_ctrl)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)

        lbl_top = wx.StaticText(
            self,
            label="Escolha um preset de cadeia para aplicar na camada atual ou salve sua cadeia personalizada:",
        )
        root.Add(lbl_top, 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Lista de Presets de Cadeia de Efeitos")
        self.list_ctrl.InsertColumn(0, "#", width=40)
        self.list_ctrl.InsertColumn(1, "Nome do Preset", width=270)
        self.list_ctrl.InsertColumn(2, "Tipo", width=85)
        self.list_ctrl.InsertColumn(3, "Qtd. Plugins", width=95)
        self.list_ctrl.InsertColumn(4, "Descrição", width=240)

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_list_char)
        root.Add(self.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)

        save_row = wx.BoxSizer(wx.HORIZONTAL)
        lbl_save = wx.StaticText(self, label="&Nome para salvar cadeia atual:")
        self.txt_name = wx.TextCtrl(self)
        self.txt_name.SetName("Nome para salvar a cadeia de efeitos atual")
        self.btn_save = wx.Button(self, wx.ID_ANY, "&Salvar Cadeia Atual (Ctrl+S)")
        self.btn_save.Bind(wx.EVT_BUTTON, lambda _e: self._save_current_chain())

        save_row.Add(lbl_save, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        save_row.Add(self.txt_name, 1, wx.RIGHT | wx.EXPAND, 6)
        save_row.Add(self.btn_save, 0)
        root.Add(save_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_apply = wx.Button(self, wx.ID_OK, "&Aplicar Preset (Enter)")
        self.btn_delete = wx.Button(self, wx.ID_ANY, "E&xcluir Preset (Del)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")

        self.btn_apply.Bind(wx.EVT_BUTTON, lambda _e: self._apply_selected_and_close())
        self.btn_delete.Bind(wx.EVT_BUTTON, lambda _e: self._delete_selected())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_cancel())

        btn_row.Add(self.btn_apply, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_delete, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_close, 0)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def refresh_presets(self) -> None:
        res = list_vst_chain_presets()
        self.presets = list(res.get("presets", []))
        self.list_ctrl.Freeze()
        try:
            if self.list_ctrl.GetItemCount() == len(self.presets):
                for idx, p in enumerate(self.presets):
                    self.list_ctrl.SetItem(idx, 0, str(idx + 1))
                    self.list_ctrl.SetItem(idx, 1, p.get("name", ""))
                    self.list_ctrl.SetItem(idx, 2, "Fábrica" if p.get("factory") else "Usuário")
                    self.list_ctrl.SetItem(idx, 3, f"{len(p.get('plugins', []))} plugins")
                    self.list_ctrl.SetItem(idx, 4, p.get("description", ""))
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, p in enumerate(self.presets):
                    row = self.list_ctrl.InsertItem(idx, str(idx + 1))
                    self.list_ctrl.SetItem(row, 1, p.get("name", ""))
                    self.list_ctrl.SetItem(row, 2, "Fábrica" if p.get("factory") else "Usuário")
                    self.list_ctrl.SetItem(row, 3, f"{len(p.get('plugins', []))} plugins")
                    self.list_ctrl.SetItem(row, 4, p.get("description", ""))
            if self.presets:
                self.selected_index = max(0, min(self.selected_index, len(self.presets) - 1))
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
        finally:
            self.list_ctrl.Thaw()

    def _current_preset(self) -> Optional[Dict[str, Any]]:
        if not self.presets:
            return None
        return self.presets[max(0, min(self.selected_index, len(self.presets) - 1))]

    def _announce_current(self) -> None:
        p = self._current_preset()
        if not p:
            return
        kind = "Preset de Fábrica" if p.get("factory") else "Preset do Usuário"
        self.ctrl.announce(
            f"{self.selected_index + 1} de {len(self.presets)}: {p.get('name')} ({kind}, {len(p.get('plugins', []))} plugins) — {p.get('description', '')}",
            assertive=True,
        )

    def _on_list_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        if code == wx.WXK_ESCAPE:
            self._close_cancel()
            return
        if ctrl and code == ord("S"):
            self._save_current_chain()
            return
        event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_DOWN:
            if self.presets:
                self.selected_index = (self.selected_index + 1) % len(self.presets)
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
                self._announce_current()
            return
        if code == wx.WXK_UP:
            if self.presets:
                self.selected_index = (self.selected_index - 1) % len(self.presets)
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
                self._announce_current()
            return
        if code == wx.WXK_HOME:
            if self.presets:
                self.selected_index = 0
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
                self._announce_current()
            return
        if code == wx.WXK_END:
            if self.presets:
                self.selected_index = len(self.presets) - 1
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
                self._announce_current()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._apply_selected_and_close()
            return
        if code in (wx.WXK_DELETE, wx.WXK_BACK):
            self._delete_selected()
            return
        event.Skip()

    def _save_current_chain(self) -> None:
        name = (self.txt_name.GetValue() or "").strip()
        if not name:
            bus = self.ctrl.project.stems.get(self.layer)
            name = f"Cadeia {bus.name if bus else self.layer.value} ({len(self.presets) + 1})"
        res = save_vst_chain_preset(
            VstPresetSaveRequest(
                name=name,
                layer=self.layer,
                target_type=self.target_type,
                target_id=self.target_id,
                active_panel="VST_RACK",
            )
        )
        if res.get("ok"):
            self.txt_name.SetValue("")
            self.refresh_presets()
            self.selected_index = len(self.presets) - 1
            self.refresh_presets()
        self.ctrl.announce(res.get("spoken", "Preset salvo."), assertive=True)

    def _delete_selected(self) -> None:
        p = self._current_preset()
        if not p:
            return
        res = delete_vst_chain_preset(
            VstPresetDeleteRequest(preset_id=p["id"], active_panel="VST_RACK")
        )
        self.refresh_presets()
        self.ctrl.announce(res.get("spoken", "Preset removido."), assertive=True)

    def _apply_selected_and_close(self) -> None:
        p = self._current_preset()
        if not p:
            self._close_cancel()
            return
        res = apply_vst_chain_preset(
            VstPresetApplyRequest(
                preset_id=p["id"],
                layer=self.layer,
                target_type=self.target_type,
                target_id=self.target_id,
                replace_existing=True,
                active_panel="VST_RACK",
            )
        )
        self.applied_spoken = res.get("spoken", "Preset aplicado.")
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_origin()

    def _close_cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_origin()
        self.ctrl.announce("Presets de cadeia fechado.", assertive=True)

    def _restore_origin(self) -> None:
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            "Diálogo de Presets FX fechado; foco restaurado ao Rack VST",
            active_element_id="vst-rack-chain-list",
        )
        safe_focus(self.origin_control)
