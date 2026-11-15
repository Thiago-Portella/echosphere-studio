# Role: controller
"""Painel 3: Mixer Inteligente de 4 Camadas (SceneMixerPanel — Alt+3) em wxPython."""

from __future__ import annotations

from typing import Any, Dict, List

import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog

STEM_ORDER: List[StemLayer] = [
    StemLayer.VOICES,
    StemLayer.SFX,
    StemLayer.AMBIENCE,
    StemLayer.MUSIC,
]

STEM_ROLES: Dict[StemLayer, str] = {
    StemLayer.VOICES: "Canal Mestre de Prioridade (Âncora do Auto-Ducking)",
    StemLayer.SFX: "Sincronizado por Palavra-Âncora no Roteiro",
    StemLayer.AMBIENCE: "Auto-Ducking Espectral durante Fala (300Hz-3.5kHz)",
    StemLayer.MUSIC: "Auto-Ducking Espectral durante Fala (-12.0 dB)",
}


class SceneMixerPanel(wx.Panel):
    """Mixer de 4 Camadas com controles nativos Win32, Auto-Ducking e Inspeção Vertical."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Mixer de 4 Camadas")
        self.controller = controller

        self.selected_idx: int = 0
        self.vertical_inspection_mode: bool = False
        self._updating_ui = False

        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Mixer de 4 Camadas (Setas Cima/Baixo: camada | Esq/Dir: ganho dB | M: Mute | S: Solo | D: Auto-Ducking | Shift+D: Configurar Ducking | I: Inspeção Vertical | H: Saúde da Mix)",
        )
        root_sizer.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 6)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Busses do Mixer de 4 Camadas")
        self.list_ctrl.InsertColumn(0, "Camada (Stem Bus)", width=250)
        self.list_ctrl.InsertColumn(1, "Estado (M/S)", width=110)
        self.list_ctrl.InsertColumn(2, "Ganho (dB)", width=100)
        self.list_ctrl.InsertColumn(3, "Pan Estéreo", width=110)
        self.list_ctrl.InsertColumn(4, "Auto-Ducking", width=150)
        self.list_ctrl.InsertColumn(5, "Papel Acústico", width=290)
        self.list_ctrl.InsertColumn(6, "Plugins na Cadeia", width=220)

        root_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        ctrl_box = wx.StaticBoxSizer(wx.HORIZONTAL, self, "Controles Diretos da Camada Selecionada")
        box_parent = ctrl_box.GetStaticBox()

        self.chk_ducking = wx.CheckBox(box_parent, label="Auto-&Ducking Espectral (D)")
        self.chk_ducking.SetName("Auto-Ducking Espectral Inteligente")

        self.btn_mute = wx.Button(box_parent, label="&Mute (M)")
        self.btn_solo = wx.Button(box_parent, label="&Solo (S)")
        self.btn_duck_cfg = wx.Button(box_parent, label="Configurar D&ucking (Shift+D)")
        self.btn_gain_down = wx.Button(box_parent, label="-1.5 dB")
        self.btn_gain_up = wx.Button(box_parent, label="+1.5 dB")
        self.btn_toggle_inspect = wx.Button(box_parent, label="Modo &Inspeção Vertical (I)")
        self.btn_health = wx.Button(box_parent, label="Resumo de &Saúde da Mix (H)")

        ctrl_box.Add(self.chk_ducking, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 6)
        ctrl_box.Add(self.btn_mute, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_solo, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_duck_cfg, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_gain_down, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_gain_up, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_toggle_inspect, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        ctrl_box.Add(self.btn_health, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)

        root_sizer.Add(ctrl_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.SetSizer(root_sizer)

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda evt: None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

        self.chk_ducking.Bind(wx.EVT_CHECKBOX, lambda evt: self.toggle_ducking())
        self.btn_mute.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_mute())
        self.btn_solo.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_solo())
        self.btn_duck_cfg.Bind(wx.EVT_BUTTON, lambda evt: self.open_ducking_config_dialog())
        self.btn_gain_down.Bind(wx.EVT_BUTTON, lambda evt: self.adjust_selected_gain(-1.5))
        self.btn_gain_up.Bind(wx.EVT_BUTTON, lambda evt: self.adjust_selected_gain(1.5))
        self.btn_toggle_inspect.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_vertical_inspection())
        self.btn_health.Bind(wx.EVT_BUTTON, lambda evt: self.announce_mix_health())

    def focus_main_control(self) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("mixer-focus-zone", "MIXER")
        self.list_ctrl.SetFocus()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("mixer-focus-zone", "MIXER")
        event.Skip()

    @property
    def selected_layer(self) -> StemLayer:
        return STEM_ORDER[max(0, min(len(STEM_ORDER) - 1, self.selected_idx))]

    def _format_pan(self, pan: float) -> str:
        pct = int(round(pan * 100))
        if pct == 0:
            return "Centro (C)"
        return f"{abs(pct)}% Esquerda" if pct < 0 else f"{pct}% Direita"

    def sync_from_project(self) -> None:
        self._updating_ui = True
        try:
            proj = self.controller.project
            cur_bus = proj.stems.get(self.selected_layer)
            if cur_bus:
                self.chk_ducking.SetValue(bool(cur_bus.ducking.enabled))

            reuse_rows = self.list_ctrl.GetItemCount() == len(STEM_ORDER)
            if not reuse_rows:
                self.list_ctrl.DeleteAllItems()
            for idx, layer in enumerate(STEM_ORDER):
                bus = proj.stems.get(layer)
                name = bus.name if bus else layer.value
                gain = float(bus.gain_db) if bus else 0.0
                pan = float(bus.pan) if bus else 0.0
                is_muted = bool(bus and getattr(bus, "muted", False))
                is_solo = bool(bus and getattr(bus, "solo", False))
                if is_solo and is_muted:
                    state_str = "SOLO + MUDO"
                elif is_solo:
                    state_str = "SOLO"
                elif is_muted:
                    state_str = "MUDO"
                else:
                    state_str = "Ativo"
                duck_str = (
                    f"ATIVO ({float(bus.ducking.reduction_db):.1f} dB)"
                    if (bus and bus.ducking.enabled)
                    else "DESATIVADO"
                )
                chain = bus.fx_chain if bus else []
                active_plugins = [p.name for p in chain if not p.bypassed]
                plugin_str = ", ".join(active_plugins) if active_plugins else "Nenhum plugin ativo"

                if reuse_rows:
                    row = idx
                    self.list_ctrl.SetItem(row, 0, name)
                else:
                    row = self.list_ctrl.InsertItem(idx, name)
                self.list_ctrl.SetItem(row, 1, state_str)
                self.list_ctrl.SetItem(row, 2, f"{gain:+.1f} dB")
                self.list_ctrl.SetItem(row, 3, self._format_pan(pan))
                self.list_ctrl.SetItem(row, 4, duck_str)
                self.list_ctrl.SetItem(row, 5, STEM_ROLES[layer])
                self.list_ctrl.SetItem(row, 6, plugin_str)

            if self.list_ctrl.GetFirstSelected() != self.selected_idx:
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        if 0 <= idx < len(STEM_ORDER):
            self.selected_idx = idx
            self.announce_current_layer()
        event.Skip()

    def announce_current_layer(self, prefix: str = "") -> None:
        bus = self.controller.project.stems.get(self.selected_layer)
        if not bus:
            return
        head = f"{prefix} " if prefix else ""
        is_muted = bool(getattr(bus, "muted", False))
        is_solo = bool(getattr(bus, "solo", False))
        flags = []
        if is_solo:
            flags.append("EM SOLO")
        if is_muted:
            flags.append("EM MUTE")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        duck = (
            f"Ducking ATIVO ({float(bus.ducking.reduction_db):.1f} dB)"
            if bus.ducking.enabled
            else "Ducking DESATIVADO"
        )
        self.controller.announce(
            f"{head}{bus.name}{flag_str} ({self.selected_idx + 1} de {len(STEM_ORDER)}): {bus.gain_db:+.1f} dB, "
            f"Pan {self._format_pan(bus.pan)}, {duck}."
        )

    def select_layer_index(self, idx: int, prefix: str = "") -> None:
        self.selected_idx = idx % len(STEM_ORDER)
        self.sync_from_project()
        self.announce_current_layer(prefix=prefix)

    def adjust_selected_gain(self, delta_db: float) -> None:
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        cur_gain = float(bus.gain_db) if bus else 0.0
        new_gain = max(-48.0, min(12.0, round(cur_gain + delta_db, 1)))
        hit_floor = (new_gain <= -48.0 and cur_gain <= -48.0 and delta_db < 0) or (new_gain <= -48.0 and cur_gain > -48.0)
        hit_ceiling = (new_gain >= 12.0 and cur_gain >= 12.0 and delta_db > 0) or (new_gain >= 12.0 and cur_gain < 12.0)

        self.controller.silence_announcer()
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, gain_db=new_gain))
        self.sync_from_project()

        if not self.controller.project.is_playing:
            cursor_ms = self.controller.project.cursor_ms
            self.controller.start_playback(cursor_ms=cursor_ms, mode="CONTINUOUS")

        if hit_floor or hit_ceiling:
            bus_name = bus.name if bus else layer.value
            self.controller.announce(f"Limite de volume atingido em {bus_name}: {new_gain:+.1f} dB.")

    def adjust_selected_pan(self, delta_pan: float) -> None:
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        cur_pan = float(bus.pan) if bus else 0.0
        new_pan = max(-1.0, min(1.0, round(cur_pan + delta_pan, 2)))
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, pan=new_pan))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Pan: {self._format_pan(new_pan)}")

    def toggle_ducking(self) -> None:
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(bus.ducking.enabled) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, ducking_enabled=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Auto-Ducking {'Ativado' if next_val else 'Desativado'}")

    def toggle_mute(self) -> None:
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(getattr(bus, "muted", False)) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, muted=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Mute {'Ativado' if next_val else 'Desativado'}")

    def toggle_solo(self) -> None:
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(getattr(bus, "solo", False)) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, solo=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Solo {'Ativado' if next_val else 'Desativado'}")

    def open_ducking_config_dialog(self) -> None:
        dlg = DuckingConfigDialog(
            parent=self,
            controller=self.controller,
            layer=self.selected_layer,
            origin_element_id="mixer-focus-zone",
            origin_control=self.list_ctrl,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.sync_from_project()

    def toggle_vertical_inspection(self) -> None:
        self.vertical_inspection_mode = not self.vertical_inspection_mode
        if self.vertical_inspection_mode:
            self.controller.announce(
                "Modo de Inspeção Vertical ativado: Setas Cima e Baixo ajustam o ganho em dB, Setas Esquerda e Direita ajustam o Pan Estéreo, tecla L troca de camada."
            )
        else:
            self.controller.announce(
                "Modo Padrão do Mixer ativado: Setas Cima e Baixo selecionam a camada, Setas Esquerda e Direita ajustam o ganho em dB."
            )

    def announce_mix_health(self) -> None:
        self.controller.request_mix_summary()

    def open_layer_dropdown(self) -> None:
        proj = self.controller.project
        items = [
            CycleDropdownItem(
                id=str(idx),
                label=proj.stems[layer].name if layer in proj.stems else layer.value,
                description=f"Ganho atual: {float(proj.stems[layer].gain_db if layer in proj.stems else 0.0):+.1f} dB",
                is_current=(idx == self.selected_idx),
            )
            for idx, layer in enumerate(STEM_ORDER)
        ]
        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title="Camada do Mixer (Ctrl+L)",
            items=items,
            initial_selected_idx=self.selected_idx,
            origin_element_id="mixer-focus-zone",
            origin_control=self.list_ctrl,
            on_select=lambda it: self.select_layer_index(int(it.id)),
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        if code == ord("L") and not alt:
            if ctrl:
                self.open_layer_dropdown()
            else:
                self.select_layer_index(self.selected_idx + (-1 if shift else 1))
            return

        if code == ord("D") and not alt:
            if shift or ctrl:
                self.open_ducking_config_dialog()
            else:
                self.toggle_ducking()
            return

        if code == ord("I") and not ctrl and not alt:
            self.toggle_vertical_inspection()
            return

        if code == ord("M") and not ctrl and not alt:
            self.toggle_mute()
            return

        if code == ord("S") and not ctrl and not alt:
            self.toggle_solo()
            return

        if code == ord("H") and not ctrl and not alt:
            self.announce_mix_health()
            return

        if self.vertical_inspection_mode:
            if code == wx.WXK_UP:
                self.adjust_selected_gain(0.5 if shift else 1.5)
                return
            if code == wx.WXK_DOWN:
                self.adjust_selected_gain(-0.5 if shift else -1.5)
                return
            if code == wx.WXK_LEFT:
                self.adjust_selected_pan(-0.02 if shift else -0.10)
                return
            if code == wx.WXK_RIGHT:
                self.adjust_selected_pan(0.02 if shift else 0.10)
                return
        else:
            if code == wx.WXK_UP:
                self.select_layer_index(max(0, self.selected_idx - 1))
                return
            if code == wx.WXK_DOWN:
                self.select_layer_index(min(len(STEM_ORDER) - 1, self.selected_idx + 1))
                return
            if code == wx.WXK_LEFT:
                self.adjust_selected_gain(-0.5 if shift else -1.5)
                return
            if code == wx.WXK_RIGHT:
                self.adjust_selected_gain(0.5 if shift else 1.5)
                return

        event.Skip()

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_up = wx.NewIdRef()
        id_down = wx.NewIdRef()
        id_mute = wx.NewIdRef()
        id_solo = wx.NewIdRef()
        id_duck = wx.NewIdRef()
        id_duck_cfg = wx.NewIdRef()
        id_insp = wx.NewIdRef()
        id_health = wx.NewIdRef()

        menu.Append(id_up, "Aumentar Ganho (+1.5 dB)\tSeta Direita")
        menu.Append(id_down, "Reduzir Ganho (-1.5 dB)\tSeta Esquerda")
        menu.AppendSeparator()
        menu.Append(id_mute, "Alternar Mute (Silenciar Camada)\tM")
        menu.Append(id_solo, "Alternar Solo (Isolar Camada)\tS")
        menu.AppendSeparator()
        menu.Append(id_duck, "Alternar Auto-Ducking Espectral\tD")
        menu.Append(id_duck_cfg, "Configurar Parâmetros Finos de Auto-Ducking...\tShift+D")
        menu.Append(id_insp, "Alternar Modo de Inspeção Vertical\tI")
        menu.Append(id_health, "Ouvir Resumo de Saúde da Mixagem\tH")

        self.Bind(wx.EVT_MENU, lambda e: self.adjust_selected_gain(1.5), id=id_up)
        self.Bind(wx.EVT_MENU, lambda e: self.adjust_selected_gain(-1.5), id=id_down)
        self.Bind(wx.EVT_MENU, lambda e: self.toggle_mute(), id=id_mute)
        self.Bind(wx.EVT_MENU, lambda e: self.toggle_solo(), id=id_solo)
        self.Bind(wx.EVT_MENU, lambda e: self.toggle_ducking(), id=id_duck)
        self.Bind(wx.EVT_MENU, lambda e: self.open_ducking_config_dialog(), id=id_duck_cfg)
        self.Bind(wx.EVT_MENU, lambda e: self.toggle_vertical_inspection(), id=id_insp)
        self.Bind(wx.EVT_MENU, lambda e: self.announce_mix_health(), id=id_health)

        self.PopupMenu(menu)
        menu.Destroy()
