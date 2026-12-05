# Role: controller
"""Configuração Fina de Auto-Ducking Espectral em wxPython."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional
import wx

from backend.main import StemUpdateRequest, update_stem_parameters
from backend.models.project import StemBusConfig, StemLayer
from ui_wx.focus_guard import allow_tab_in_char, bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class DuckingConfigDialog(wx.Dialog):

    PARAM_SPECS: List[Dict[str, Any]] = [
        {"key": "enabled", "label": "Estado do Auto-Ducking", "kind": "bool"},
        {"key": "reduction_db", "label": "Atenuação quando a Voz Entra (Reduction)", "kind": "float", "unit": "dB", "step": 1.0, "fine": 0.5, "coarse": 3.0},
        {"key": "threshold_db", "label": "Sensibilidade / Limiar da Voz (Threshold)", "kind": "float", "unit": "dB", "step": 1.0, "fine": 0.5, "coarse": 3.0},
        {"key": "attack_ms", "label": "Velocidade de Descida (Attack)", "kind": "float", "unit": "ms", "step": 10.0, "fine": 5.0, "coarse": 50.0},
        {"key": "release_ms", "label": "Velocidade de Retorno (Release)", "kind": "float", "unit": "ms", "step": 50.0, "fine": 20.0, "coarse": 200.0},
        {"key": "spectral_voice_priority", "label": "Cavidade Espectral na Faixa da Voz (300Hz–3.5kHz)", "kind": "bool"},
    ]

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        layer: StemLayer,
        origin_element_id: str = "mixer-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        bus = controller.project.stems.get(layer)
        bus_name = bus.name if bus else layer.value
        super().__init__(
            parent,
            title=f"Configuração de Auto-Ducking — {bus_name}",
            size=(680, 380),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.layer = layer
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.selected_index = 0

        self._build_ui()
        self.refresh_list()
        self.CentreOnParent()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id, controller=self.ctrl,
        )

        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Diálogo de Configuração de Auto-Ducking aberto para {bus_name}",
            active_element_id="ducking-config-list",
        )
        self.ctrl.announce(
            f"Configuração de Auto-Ducking para {bus_name}. "
            f"Use Setas Cima e Baixo para escolher o parâmetro, Esquerda e Direita para ajustar, R para padrão de fábrica e Enter ou Escape para fechar.",
            assertive=False,
        )
        schedule_safe_focus(self.list_ctrl)

    def _bus(self) -> Optional[StemBusConfig]:
        return self.ctrl.project.stems.get(self.layer)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label="Ajuste como a Ambiência ou Música abre espaço automaticamente quando um personagem fala:",
        )
        root.Add(lbl, 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Parâmetros de Auto-Ducking")
        self.list_ctrl.InsertColumn(0, "Parâmetro", width=380)
        self.list_ctrl.InsertColumn(1, "Valor Atual", width=220)

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        root.Add(self.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_reset = wx.Button(self, wx.ID_ANY, "&Restaurar Padrão (R)")
        self.btn_close = wx.Button(self, wx.ID_OK, "&Concluir (Enter / Esc)")
        self.btn_reset.Bind(wx.EVT_BUTTON, lambda _e: self._reset_defaults())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        btn_row.Add(self.btn_reset, 0, wx.RIGHT, 8); btn_row.Add(self.btn_close, 0)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _format_val(self, spec: Dict[str, Any]) -> str:
        bus = self._bus()
        if not bus: return ""
        d = bus.ducking; k = spec["key"]
        if k == "enabled": return "ATIVADO" if d.enabled else "DESATIVADO"
        if k == "spectral_voice_priority": return "ATIVADO (300Hz–3.5kHz)" if d.spectral_voice_priority else "DESATIVADO (Banda Larga)"
        if k == "reduction_db": return f"{d.reduction_db:+.1f} dB"
        if k == "threshold_db": return f"{d.threshold_db:+.1f} dB"
        if k == "attack_ms": return f"{d.attack_ms:.0f} ms"
        if k == "release_ms": return f"{d.release_ms:.0f} ms"
        return ""

    def refresh_list(self) -> None:
        self.list_ctrl.Freeze()
        try:
            if self.list_ctrl.GetItemCount() == len(self.PARAM_SPECS):
                for idx, spec in enumerate(self.PARAM_SPECS):
                    self.list_ctrl.SetItem(idx, 1, self._format_val(spec))
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, spec in enumerate(self.PARAM_SPECS):
                    row = self.list_ctrl.InsertItem(idx, spec["label"])
                    self.list_ctrl.SetItem(row, 1, self._format_val(spec))
            self.selected_index = max(0, min(self.selected_index, len(self.PARAM_SPECS) - 1))
            self.list_ctrl.Select(self.selected_index)
            self.list_ctrl.Focus(self.selected_index)
        finally:
            self.list_ctrl.Thaw()

    def _announce_current(self) -> None:
        spec = self.PARAM_SPECS[self.selected_index]
        val_str = self._format_val(spec)
        self.ctrl.announce(f"{spec['label']}: {val_str}", assertive=True)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._close_dialog()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_close", None)):
                event.Skip()
                return
            if not is_rep:
                self._close_dialog()
            return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        shift, ctrl, alt = event.ShiftDown(), event.ControlDown(), event.AltDown()
        is_rep = is_auto_repeat(event)

        if alt:
            event.Skip()
            return
        if code == wx.WXK_DOWN and not ctrl:
            self.selected_index = (self.selected_index + 1) % len(self.PARAM_SPECS)
            self.refresh_list()
            self._announce_current()
            return
        if code == wx.WXK_UP and not ctrl:
            self.selected_index = (self.selected_index - 1) % len(self.PARAM_SPECS)
            self.refresh_list()
            self._announce_current()
            return
        if code in (wx.WXK_LEFT, wx.WXK_RIGHT) or (code == wx.WXK_SPACE and not ctrl):
            if is_rep and (code == wx.WXK_SPACE or self.PARAM_SPECS[self.selected_index]["kind"] == "bool"):
                return
            direction = -1 if code == wx.WXK_LEFT else 1
            self._adjust_current(direction, shift=shift, ctrl=ctrl, is_space=(code == wx.WXK_SPACE))
            return
        if code == ord("R") and not ctrl:
            if not is_rep:
                self._reset_defaults()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl:
            if not is_rep:
                self._close_dialog()
            return
        event.Skip()

    def _adjust_current(self, direction: int, shift: bool = False, ctrl: bool = False, is_space: bool = False) -> None:
        bus = self._bus()
        if not bus:
            return
        spec = self.PARAM_SPECS[self.selected_index]
        k = spec["key"]
        d = bus.ducking

        if spec["kind"] == "bool":
            if k == "enabled":
                update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_enabled=not d.enabled))
            else:
                update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_spectral=not d.spectral_voice_priority))
            self.refresh_list()
            self._announce_current()
            return

        if is_space:
            self._announce_current()
            return

        step = spec["fine"] if shift else (spec["coarse"] if ctrl else spec["step"])
        delta = step * direction

        if k == "reduction_db":
            update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_reduction_db=d.reduction_db + delta))
        elif k == "threshold_db":
            update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_threshold_db=d.threshold_db + delta))
        elif k == "attack_ms":
            update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_attack_ms=d.attack_ms + delta))
        elif k == "release_ms":
            update_stem_parameters(StemUpdateRequest(layer=self.layer, ducking_release_ms=d.release_ms + delta))

        self.refresh_list()
        self._announce_current()

    def _reset_defaults(self) -> None:
        update_stem_parameters(
            StemUpdateRequest(
                layer=self.layer,
                ducking_enabled=True,
                ducking_reduction_db=-12.0,
                ducking_threshold_db=-32.0,
                ducking_attack_ms=40.0,
                ducking_release_ms=350.0,
                ducking_spectral=True,
            )
        )
        self.refresh_list()
        self.ctrl.announce("Parâmetros de Auto-Ducking restaurados para o padrão de fábrica.", assertive=True)

    def _close_dialog(self) -> None:
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()
