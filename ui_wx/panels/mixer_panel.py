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
from ui_wx.focus_guard import is_auto_repeat
from ui_wx.studio_pro_actions import adjust_master_bus_gain, handle_mixer_pro_key, toggle_master_mono_check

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
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda evt: evt.Skip() if evt.GetKeyCode() == wx.WXK_TAB else None)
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
            cur_bus = proj.stems.get(self.selected_layer) if self.selected_idx < 4 else None
            is_stem = cur_bus is not None
            self.chk_ducking.Enable(is_stem)
            self.btn_solo.Enable(is_stem)
            self.btn_duck_cfg.Enable(is_stem)
            if cur_bus:
                self.chk_ducking.SetValue(bool(cur_bus.ducking.enabled))
            total_rows = len(STEM_ORDER) + 1
            reuse_rows = self.list_ctrl.GetItemCount() == total_rows
            if not reuse_rows:
                self.list_ctrl.DeleteAllItems()
            for idx, layer in enumerate(STEM_ORDER):
                bus = proj.stems.get(layer)
                name = bus.name if bus else layer.value
                gain, pan = (float(bus.gain_db) if bus else 0.0), (float(bus.pan) if bus else 0.0)
                is_m, is_s = bool(bus and getattr(bus, "muted", False)), bool(bus and getattr(bus, "solo", False))
                state_str = "SOLO + MUDO" if (is_s and is_m) else ("SOLO" if is_s else ("MUDO" if is_m else "Ativo"))
                duck_str = f"ATIVO ({float(bus.ducking.reduction_db):.1f} dB)" if (bus and bus.ducking.enabled) else "DESATIVADO"
                active_plugins = [p.name for p in (bus.fx_chain if bus else []) if not p.bypassed]
                plugin_str = ", ".join(active_plugins) if active_plugins else "Nenhum plugin ativo"
                row = idx if reuse_rows else self.list_ctrl.InsertItem(idx, name)
                if reuse_rows: self.list_ctrl.SetItem(row, 0, name)
                for ci, cv in enumerate((state_str, f"{gain:+.1f} dB", self._format_pan(pan), duck_str, STEM_ROLES[layer], plugin_str), start=1):
                    self.list_ctrl.SetItem(row, ci, cv)
            st = proj.settings
            m_state = "MONO ATIVO" if getattr(st, "master_mono_check", False) else "Estéreo"
            m_gain = float(getattr(st, "master_gain_db", 0.0) or 0.0)
            m_ceil = float(getattr(st, "master_ceiling_dbtp", -1.0) or -1.0)
            m_plugs = ", ".join([p.name for p in (proj.master_fx_chain or []) if not p.bypassed]) or "Nenhum plugin ativo"
            mrow = 4 if reuse_rows else self.list_ctrl.InsertItem(4, "Canal 5: Master Bus (Saída Final)")
            if reuse_rows: self.list_ctrl.SetItem(mrow, 0, "Canal 5: Master Bus (Saída Final)")
            for ci, cv in enumerate((m_state, f"{m_gain:+.1f} dB", "Centro (C)", f"Teto {m_ceil:.1f} dBTP", f"Alvo {proj.target_lufs:.1f} LUFS (M: Mono)", m_plugs), start=1):
                self.list_ctrl.SetItem(mrow, ci, cv)
            if self.list_ctrl.GetFirstSelected() != self.selected_idx:
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        if 0 <= idx <= len(STEM_ORDER):
            self.selected_idx = idx
            self.announce_current_layer()
        event.Skip()

    def announce_current_layer(self, prefix: str = "") -> None:
        head = f"{prefix} " if prefix else ""
        if self.selected_idx == len(STEM_ORDER):
            st = self.controller.project.settings
            m_mode = "MONO" if getattr(st, "master_mono_check", False) else "Estéreo"
            m_gain = float(getattr(st, "master_gain_db", 0.0) or 0.0)
            m_ceil = float(getattr(st, "master_ceiling_dbtp", -1.0) or -1.0)
            self.controller.announce(f"{head}Master Bus (5 de 5): {m_gain:+.1f} dB, teto {m_ceil:.1f} dBTP, modo {m_mode}.")
            return
        bus = self.controller.project.stems.get(self.selected_layer)
        if not bus:
            return
        clean_name = bus.name.split(": ", 1)[-1] if bus.name.startswith("Camada ") and ": " in bus.name else bus.name
        flags = [f for cond, f in ((getattr(bus, "solo", False), "EM SOLO"), (getattr(bus, "muted", False), "EM MUTE")) if cond]
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        extras = []
        if int(round(bus.pan * 100)) != 0:
            extras.append(f"Pan {self._format_pan(bus.pan)}")
        if bus.ducking.enabled:
            extras.append(f"Ducking ATIVO ({float(bus.ducking.reduction_db):.1f} dB)")
        extra_str = f", {', '.join(extras)}" if extras else ""
        self.controller.announce(
            f"{head}{clean_name}{flag_str} ({self.selected_idx + 1} de {len(STEM_ORDER) + 1}): {bus.gain_db:+.1f} dB{extra_str}."
        )

    def select_layer_index(self, idx: int, prefix: str = "") -> None:
        self.selected_idx = idx % (len(STEM_ORDER) + 1)
        self.sync_from_project()
        self.announce_current_layer(prefix=prefix)

    def adjust_selected_gain(self, delta_db: float) -> None:
        if self.selected_idx == len(STEM_ORDER):
            adjust_master_bus_gain(self, delta_db); return
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        cur_gain = float(bus.gain_db) if bus else 0.0
        new_gain = max(-48.0, min(12.0, round(cur_gain + delta_db, 1)))
        hit_floor = (new_gain <= -48.0 and cur_gain <= -48.0 and delta_db < 0) or (new_gain <= -48.0 and cur_gain > -48.0)
        hit_ceiling = (new_gain >= 12.0 and cur_gain >= 12.0 and delta_db > 0) or (new_gain >= 12.0 and cur_gain < 12.0)

        self.controller.silence_announcer()
        bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, gain_db=new_gain))
        self.sync_from_project()

        if not self.controller.project.is_playing:
            self.controller.start_playback(cursor_ms=self.controller.project.cursor_ms, mode="CONTINUOUS")

        if hit_floor or hit_ceiling:
            self.controller.announce(f"{new_gain:+.1f} dB ({'máximo' if hit_ceiling else 'mínimo'}).")

    def adjust_selected_pan(self, delta_pan: float) -> None:
        if self.selected_idx == len(STEM_ORDER):
            self.controller.announce("Master Bus não possui controle de Pan (use M para alternar Mono/Estéreo)."); return
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        cur_pan = float(bus.pan) if bus else 0.0
        new_pan = max(-1.0, min(1.0, round(cur_pan + delta_pan, 2)))
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, pan=new_pan))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Pan: {self._format_pan(new_pan)}")

    def toggle_ducking(self) -> None:
        if self.selected_idx == len(STEM_ORDER):
            self.controller.announce("Auto-Ducking não se aplica ao Master Bus."); return
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(bus.ducking.enabled) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, ducking_enabled=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Auto-Ducking {'Ativado' if next_val else 'Desativado'}")

    def toggle_mute(self) -> None:
        if self.selected_idx == len(STEM_ORDER):
            toggle_master_mono_check(self); return
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(getattr(bus, "muted", False)) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, muted=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Mute {'Ativado' if next_val else 'Desativado'}")

    def toggle_solo(self) -> None:
        if self.selected_idx == len(STEM_ORDER):
            self.controller.announce("Solo não se aplica ao Master Bus."); return
        layer = self.selected_layer
        bus = self.controller.project.stems.get(layer)
        next_val = not bool(getattr(bus, "solo", False)) if bus else True
        resp = bm.update_stem_parameters(bm.StemUpdateRequest(layer=layer, solo=next_val))
        self.sync_from_project()
        self.controller.announce(resp.get("spoken") or f"Solo {'Ativado' if next_val else 'Desativado'}")

    def open_ducking_config_dialog(self) -> None:
        if self.selected_idx == len(STEM_ORDER):
            self.controller.announce("Configuração de Auto-Ducking não se aplica ao Master Bus."); return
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
            CycleDropdownItem(id=str(idx), label=proj.stems[layer].name if layer in proj.stems else layer.value, description=f"Ganho atual: {float(proj.stems[layer].gain_db if layer in proj.stems else 0.0):+.1f} dB", is_current=(idx == self.selected_idx))
            for idx, layer in enumerate(STEM_ORDER)
        ] + [
            CycleDropdownItem(id=str(len(STEM_ORDER)), label="Canal 5: Master Bus (Saída Final)", description=f"Ganho {float(proj.settings.master_gain_db):+.1f} dB", is_current=(self.selected_idx == len(STEM_ORDER)))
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
        code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
        if is_auto_repeat(event) and code not in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT):
            return
        if handle_mixer_pro_key(self, code, ctrl, shift, alt):
            return
        if code == wx.WXK_ESCAPE and not ctrl and not alt:
            frame = self.GetTopLevelParent()
            if hasattr(frame, "switch_to_panel"):
                frame.switch_to_panel("SCRIPT", announce=False)
                self.controller.announce("De volta ao Roteiro Vivo.")
            return
        if code == ord("L") and not alt:
            self.open_layer_dropdown() if ctrl else self.select_layer_index(self.selected_idx + (-1 if shift else 1)); return
        if code == ord("D") and not alt and not ctrl:
            self.open_ducking_config_dialog() if shift else self.toggle_ducking(); return
        if code == ord("I") and not ctrl and not alt:
            self.toggle_vertical_inspection(); return
        if code == ord("M") and not ctrl and not alt:
            self.toggle_mute(); return
        if code == ord("S") and not ctrl and not alt:
            self.toggle_solo(); return
        if code == ord("H") and not ctrl and not alt:
            self.announce_mix_health(); return
        if self.vertical_inspection_mode:
            if code in (wx.WXK_UP, wx.WXK_DOWN):
                self.adjust_selected_gain((0.5 if shift else 1.5) * (1 if code == wx.WXK_UP else -1)); return
            if code in (wx.WXK_LEFT, wx.WXK_RIGHT):
                self.adjust_selected_pan((0.02 if shift else 0.10) * (1 if code == wx.WXK_RIGHT else -1)); return
        else:
            if code in (wx.WXK_UP, wx.WXK_DOWN):
                nxt = max(0, self.selected_idx - 1) if code == wx.WXK_UP else min(len(STEM_ORDER), self.selected_idx + 1)
                if nxt != self.selected_idx:
                    self.selected_idx = nxt; self.sync_from_project(); self.announce_current_layer()
                return
            if code in (wx.WXK_LEFT, wx.WXK_RIGHT):
                self.adjust_selected_gain((0.5 if shift else 1.5) * (1 if code == wx.WXK_RIGHT else -1)); return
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
