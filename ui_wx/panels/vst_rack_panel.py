# Role: controller
"""Painel 4: Host Acessível de Plugins VST3 / JSFX / Nyquist (VstRackPanel — Alt+4) em wxPython."""

from __future__ import annotations

from typing import List, Optional

import wx

import backend.main as bm
from backend.models.project import PluginInstance, PluginParameter, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus
from ui_wx.panels.vst_rack_targets import (
    VstTargetItem,
    build_available_targets,
    find_inherited_active_target,
    resolve_chain_for_target,
    show_vst_context_menu,
)
from ui_wx.script_text import clean_spoken_parameter_name

SEMANTIC_CATEGORIES: List[str] = [
    "TODOS",
    "Principais",
    "Dinâmica",
    "Frequências",
    "Espaço",
    "Saída/Mix",
]


class VstRackPanel(wx.Panel):
    """Host Acessível de 60 Plugins DSP com 5 Categorias Semânticas, Auto-Gain Match e Sonda GR."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Host Acessível de Plugins VST3")
        self.controller = controller

        self.selected_layer_idx: int = 0
        self.selected_plugin_idx: int = 0
        self.selected_category_idx: int = 0
        self.selected_param_idx: int = 0
        self.catalog_cursor_idx: int = 0
        self.soloed_band_param_id: Optional[str] = None
        self._last_announced_param_category: Optional[str] = None
        self._updating_ui = False

        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Rack VST Acessível (L: Alvo | Ctrl+Tab: Plugin | Tab: Controles | A/Ctrl+A/Ins: Inserir | Del: Remover | Ctrl+Del: Limpar | Esc: Voltar | Alt+Setas: Reordenar | R: Reset | P: Presets | B: Bypass | G: Sonda GR | S: Solo EQ)",
        )
        root_sizer.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 6)

        bar_sizer = wx.BoxSizer(wx.HORIZONTAL)

        lbl_layer = wx.StaticText(self, label="&Alvo (L):")
        self.choice_layer = wx.Choice(self, choices=[])
        self.choice_layer.SetName("Alvo do Rack VST")

        lbl_plugin = wx.StaticText(self, label="&Plugin na Cadeia (Ctrl+Tab):")
        self.choice_plugin = wx.Choice(self, choices=[])
        self.choice_plugin.SetName("Plugin Selecionado na Cadeia")

        lbl_cat = wx.StaticText(self, label="Cate&goria (C / 0-5):")
        self.choice_cat = wx.Choice(self, choices=SEMANTIC_CATEGORIES)
        self.choice_cat.SetName("Categoria Semântica de Parâmetros")
        self.choice_cat.SetSelection(0)

        self.btn_bypass = wx.Button(self, label="&Bypass Auto-Gain (B)")
        self.btn_probe = wx.Button(self, label="Sonda &GR (G)")
        self.btn_presets = wx.Button(self, label="&Presets Cadeia (P)")
        self.btn_remove = wx.Button(self, label="Re&mover Plugin (Del)")
        self.btn_add = wx.Button(self, label="&Inserir Plugin (A)")

        bar_sizer.Add(lbl_layer, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.choice_layer, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        bar_sizer.Add(lbl_plugin, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.choice_plugin, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        bar_sizer.Add(lbl_cat, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.choice_cat, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        bar_sizer.Add(self.btn_bypass, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.btn_probe, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.btn_presets, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.btn_remove, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        bar_sizer.Add(self.btn_add, 0, wx.ALIGN_CENTER_VERTICAL)

        root_sizer.Add(bar_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Parâmetros Semânticos do Plugin VST")
        self.list_ctrl.InsertColumn(0, "Parâmetro", width=260)
        self.list_ctrl.InsertColumn(1, "Valor Atual", width=160)
        self.list_ctrl.InsertColumn(2, "Categoria Semântica", width=150)
        self.list_ctrl.InsertColumn(3, "Faixa Operacional", width=180)
        self.list_ctrl.InsertColumn(4, "Plugin", width=360)

        root_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.SetSizer(root_sizer)

        self.choice_layer.Bind(wx.EVT_CHOICE, self._on_choice_layer)
        self.choice_plugin.Bind(wx.EVT_CHOICE, self._on_choice_plugin)
        self.choice_cat.Bind(wx.EVT_CHOICE, self._on_choice_cat)
        self.btn_bypass.Bind(wx.EVT_BUTTON, lambda e: self.toggle_bypass())
        self.btn_probe.Bind(wx.EVT_BUTTON, lambda e: self.announce_gain_reduction_probe())
        self.btn_presets.Bind(wx.EVT_BUTTON, lambda e: self.open_fx_presets_dialog(focus_save_input=False))
        self.btn_remove.Bind(wx.EVT_BUTTON, lambda e: self.remove_current_plugin())
        self.btn_add.Bind(wx.EVT_BUTTON, lambda e: self.open_add_plugin_dropdown())

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_param_selected)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda e: e.Skip() if e.GetKeyCode() == wx.WXK_TAB else None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

    def focus_main_control(self) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("vst-rack-focus-zone", "VST_RACK")
        self.list_ctrl.SetFocus()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("vst-rack-focus-zone", "VST_RACK")
        event.Skip()

    @property
    def available_targets(self) -> List[VstTargetItem]:
        return build_available_targets(self.controller)

    @property
    def current_target(self) -> VstTargetItem:
        targets = self.available_targets
        if not targets:
            return VstTargetItem("BUS", "voices", "[Bus] Vozes & Diálogos (VOICES)", "", StemLayer.VOICES)
        idx = max(0, min(len(targets) - 1, self.selected_layer_idx))
        return targets[idx]

    @property
    def current_layer(self) -> StemLayer:
        return self.current_target.layer or StemLayer.VOICES

    @property
    def current_chain(self) -> List[PluginInstance]:
        tgt = self.current_target
        return resolve_chain_for_target(self.controller, tgt.target_type, tgt.target_id, tgt.layer)

    @property
    def current_plugin(self) -> Optional[PluginInstance]:
        chain = self.current_chain
        if not chain:
            return None
        idx = max(0, min(len(chain) - 1, self.selected_plugin_idx))
        return chain[idx]

    @property
    def filtered_parameters(self) -> List[PluginParameter]:
        plugin = self.current_plugin
        if not plugin:
            return []
        cat = SEMANTIC_CATEGORIES[self.selected_category_idx]
        if cat == "TODOS":
            return list(plugin.parameters)
        return [
            p
            for p in plugin.parameters
            if (p.category or "Principais") == cat or (cat == "Saída/Mix" and p.category in ("Saída", "Saída/Mix"))
        ]

    @property
    def current_parameter(self) -> Optional[PluginParameter]:
        params = self.filtered_parameters
        if not params:
            return None
        idx = max(0, min(len(params) - 1, self.selected_param_idx))
        return params[idx]

    def sync_from_project(self) -> None:
        self._updating_ui = True
        try:
            targets = self.available_targets
            target_labels = [t.label for t in targets] if targets else ["[Bus] Vozes & Diálogos (VOICES)"]
            if self.choice_layer.GetStrings() != target_labels:
                self.choice_layer.Set(target_labels)
            self.selected_layer_idx = max(0, min(len(targets) - 1, self.selected_layer_idx)) if targets else 0
            self.choice_layer.SetSelection(self.selected_layer_idx)

            chain = self.current_chain
            if chain:
                self.selected_plugin_idx = max(0, min(len(chain) - 1, self.selected_plugin_idx))
                plugin_labels = [
                    f"{i + 1}. {p.name} ({'BYPASS' if p.bypassed else 'ATIVO'})"
                    for i, p in enumerate(chain)
                ]
                self.choice_plugin.Set(plugin_labels)
                self.choice_plugin.SetSelection(self.selected_plugin_idx)
            else:
                self.selected_plugin_idx = 0
                self.choice_plugin.Set(["(Cadeia vazia — pressione A, Ctrl+A ou Insert para inserir)"])
                self.choice_plugin.SetSelection(0)

            self.choice_cat.SetSelection(self.selected_category_idx)

            params = self.filtered_parameters
            plugin = self.current_plugin
            if self.list_ctrl.GetItemCount() == len(params):
                for idx, p in enumerate(params):
                    val_str = f"{p.value:g} {p.unit}".strip()
                    if self.soloed_band_param_id == p.id:
                        val_str += " [SOLO EQ ATIVO]"
                    self.list_ctrl.SetItem(idx, 0, p.name)
                    self.list_ctrl.SetItem(idx, 1, val_str)
                    self.list_ctrl.SetItem(idx, 2, p.category or "Principais")
                    self.list_ctrl.SetItem(idx, 3, f"{p.min_value:g} a {p.max_value:g} {p.unit}".strip())
                    self.list_ctrl.SetItem(idx, 4, plugin.name if plugin else "")
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, p in enumerate(params):
                    row = self.list_ctrl.InsertItem(idx, p.name)
                    val_str = f"{p.value:g} {p.unit}".strip()
                    if self.soloed_band_param_id == p.id:
                        val_str += " [SOLO EQ ATIVO]"
                    self.list_ctrl.SetItem(row, 1, val_str)
                    self.list_ctrl.SetItem(row, 2, p.category or "Principais")
                    self.list_ctrl.SetItem(row, 3, f"{p.min_value:g} a {p.max_value:g} {p.unit}".strip())
                    self.list_ctrl.SetItem(row, 4, plugin.name if plugin else "")

            if params:
                self.selected_param_idx = max(0, min(len(params) - 1, self.selected_param_idx))
                if self.list_ctrl.GetFirstSelected() != self.selected_param_idx:
                    self.list_ctrl.Select(self.selected_param_idx)
                    self.list_ctrl.Focus(self.selected_param_idx)
        finally:
            self._updating_ui = False

    def select_event_target(self, event_id: str, announce: bool = True) -> bool:
        """Select a specific anchored scene event target directly in the VST Rack."""
        targets = self.available_targets
        match_idx = next(
            (i for i, t in enumerate(targets) if t.target_type == "EVENT" and t.target_id == event_id),
            -1,
        )
        if match_idx < 0:
            return False
        self.selected_layer_idx = match_idx
        self.selected_plugin_idx = 0
        self.selected_param_idx = 0
        self.sync_from_project()
        if announce:
            self.controller.announce(f"Rack VST focado no efeito ancorado: {self.current_target.label}.")
        return True

    def _ensure_visible_category(self) -> Optional[str]:
        """Reseta filtro de categoria para TODOS quando o filtro atual não possui parâmetros no plugin ativo."""
        plugin = self.current_plugin
        if plugin and self.selected_category_idx != 0 and not self.filtered_parameters and plugin.parameters:
            prev_cat = SEMANTIC_CATEGORIES[self.selected_category_idx]
            self.selected_category_idx = 0
            self.selected_param_idx = 0
            return prev_cat
        return None

    def _on_choice_layer(self, event: wx.CommandEvent) -> None:
        self.selected_layer_idx = self.choice_layer.GetSelection()
        self.selected_plugin_idx = 0
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_target()

    def _on_choice_plugin(self, event: wx.CommandEvent) -> None:
        self.selected_plugin_idx = self.choice_plugin.GetSelection()
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_plugin()

    def _on_choice_cat(self, event: wx.CommandEvent) -> None:
        self.selected_category_idx = self.choice_cat.GetSelection()
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self.sync_from_project()
        self.announce_current_category()

    def _on_param_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        params = self.filtered_parameters
        if 0 <= idx < len(params):
            self.selected_param_idx = idx
            self.announce_current_parameter()
        event.Skip()

    def announce_current_target(self) -> None:
        tgt = self.current_target
        targets = self.available_targets
        chain = self.current_chain
        first_plugin = chain[0].name if chain else "Cadeia vazia"
        self.controller.announce(
            f"Alvo do Rack VST: {tgt.label} ({self.selected_layer_idx + 1} de {len(targets)}). "
            f"{len(chain)} plugins na cadeia. Atual: {first_plugin}"
        )

    def announce_current_plugin(self) -> None:
        plugin = self.current_plugin
        chain = self.current_chain
        if not plugin:
            self._announce_empty_parameters_or_chain()
            return
        status = "Em Bypass" if plugin.bypassed else "Ativo"
        param = self.current_parameter
        p_txt = (
            f" {clean_spoken_parameter_name(param.name)}: {param.value:g} {param.unit}."
            if param
            else ""
        )
        self.controller.announce(
            f"Plugin {self.selected_plugin_idx + 1} de {len(chain)}: {plugin.name} ({status}).{p_txt}"
        )

    def announce_current_category(self) -> None:
        cat = SEMANTIC_CATEGORIES[self.selected_category_idx]
        params = self.filtered_parameters
        self._last_announced_param_category = cat
        first = (
            f" {clean_spoken_parameter_name(params[0].name)}: {params[0].value:g} {params[0].unit}."
            if params
            else " Nenhum parâmetro nesta categoria."
        )
        self.controller.announce(f"{cat} ({len(params)} parâmetros).{first}")

    def announce_current_parameter(self) -> None:
        param = self.current_parameter
        if not param:
            self.controller.announce("Nenhum parâmetro disponível.")
            return
        clean_name = clean_spoken_parameter_name(param.name)
        val_txt = f"{param.value:g} {param.unit}".strip()
        solo_txt = " [Solo de Banda Ativo]" if self.soloed_band_param_id == param.id else ""
        cat = param.category or "Principais"
        active_filter = SEMANTIC_CATEGORIES[self.selected_category_idx]
        cat_txt = ""
        if active_filter == "TODOS" and cat != self._last_announced_param_category:
            cat_txt = f", {cat}"
        self._last_announced_param_category = cat
        self.controller.announce(f"{clean_name}: {val_txt}{solo_txt}{cat_txt}")

    def cycle_target(self, direction: int) -> None:
        targets = self.available_targets
        n = len(targets) if targets else 1
        self.selected_layer_idx = (self.selected_layer_idx + direction) % n
        self.selected_plugin_idx = 0
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_target()

    def open_target_dropdown(self) -> None:
        targets = self.available_targets
        items = [
            CycleDropdownItem(
                id=str(i),
                label=tgt.label,
                description=tgt.description,
                is_current=(i == self.selected_layer_idx),
            )
            for i, tgt in enumerate(targets)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            self.selected_layer_idx = int(it.id)
            self.selected_plugin_idx = 0
            self.selected_param_idx = 0
            self._ensure_visible_category()
            self.sync_from_project()
            self.announce_current_target()

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title="Alvo do Rack VST (Ctrl+L)",
            items=items,
            initial_selected_idx=self.selected_layer_idx,
            origin_element_id="vst-rack-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def set_target(self, target_type: str, target_id: Optional[str] = None, select_plugin_id: Optional[str] = None, announce: bool = True) -> bool:
        """Seleciona programaticamente um alvo (BUS, CHARACTER, LINE, EVENT, MASTER)."""
        self.sync_from_project()
        for idx, t in enumerate(self.available_targets):
            if t.target_type.upper() == target_type.upper() and (target_id is None or str(t.target_id) == str(target_id)):
                self.selected_layer_idx, self.selected_plugin_idx, self.selected_param_idx = idx, 0, 0
                self._ensure_visible_category()
                self.sync_from_project()
                if select_plugin_id:
                    chain = self.current_chain
                    found_p = next((i for i, p in enumerate(chain) if p.plugin_id == select_plugin_id), None)
                    if found_p is not None:
                        self.selected_plugin_idx = found_p
                    else:
                        cat_idx = next((i for i, c in enumerate(self.controller.available_plugins or []) if c.get("plugin_id") == select_plugin_id), None)
                        if cat_idx is not None:
                            self.catalog_cursor_idx = cat_idx
                    self._ensure_visible_category()
                    self.sync_from_project()
                if announce:
                    self.announce_current_target()
                return True
        return False

    def cycle_plugin(self, direction: int) -> None:
        chain = self.current_chain
        if not chain:
            self.controller.announce("Cadeia vazia. Pressione A, Ctrl+A ou Insert para inserir um plugin.")
            return
        self.selected_plugin_idx = (self.selected_plugin_idx + direction) % len(chain)
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_plugin()

    def open_plugin_chain_dropdown(self) -> None:
        chain = self.current_chain
        if not chain:
            self.controller.announce("Cadeia vazia. Pressione A, Ctrl+A ou Insert para inserir um plugin.")
            return
        items = [
            CycleDropdownItem(
                id=str(i),
                label=f"{i + 1}. {p.name}",
                description="Em Bypass" if p.bypassed else "Ativo",
                is_current=(i == self.selected_plugin_idx),
            )
            for i, p in enumerate(chain)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            self.selected_plugin_idx = int(it.id)
            self.selected_param_idx = 0
            self._last_announced_param_category = None
            self._ensure_visible_category()
            self.sync_from_project()
            self.announce_current_plugin()

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title="Plugin na Cadeia (Ctrl+Tab)",
            items=items,
            initial_selected_idx=self.selected_plugin_idx,
            origin_element_id="vst-rack-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def cycle_category(self, direction: int) -> None:
        self.selected_category_idx = (self.selected_category_idx + direction) % len(SEMANTIC_CATEGORIES)
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self.sync_from_project()
        self.announce_current_category()

    def open_category_dropdown(self) -> None:
        items = [
            CycleDropdownItem(
                id=str(i),
                label=cat,
                is_current=(i == self.selected_category_idx),
            )
            for i, cat in enumerate(SEMANTIC_CATEGORIES)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            self.selected_category_idx = int(it.id)
            self.selected_param_idx = 0
            self._last_announced_param_category = None
            self.sync_from_project()
            self.announce_current_category()

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title="Categoria Semântica (Ctrl+C)",
            items=items,
            initial_selected_idx=self.selected_category_idx,
            origin_element_id="vst-rack-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _announce_empty_parameters_or_chain(self) -> None:
        plugin = self.current_plugin
        if plugin:
            cat = SEMANTIC_CATEGORIES[self.selected_category_idx]
            n_total = len(plugin.parameters or [])
            self.controller.announce(
                f"Nenhum parâmetro na categoria {cat} para {plugin.name}. "
                f"Pressione 0 para ver todos os {n_total} parâmetros ou Ctrl+Tab para trocar de plugin."
            )
            return
        inherited = find_inherited_active_target(self.available_targets, self.current_target, self.controller)
        if inherited:
            _, inh_tgt = inherited
            self.controller.announce(
                f"Nenhum plugin nesta camada ({self.current_target.label}), mas {inh_tgt.label} possui plugins ativos. "
                f"Pressione Delete para gerenciar ou remover da camada ativa, A para inserir aqui ou L para trocar de alvo."
            )
            return
        self.controller.announce(
            "Cadeia de efeitos vazia nesta camada. Pressione A para inserir um plugin, P para presets ou Escape para voltar ao roteiro."
        )

    def _selected_line_ids_for_target(self, tgt: VstTargetItem) -> Optional[List[str]]:
        if str(tgt.target_type or "").upper() != "LINE":
            return None
        sel_ids = [lid for lid in (getattr(self.controller, "selected_line_ids", None) or []) if lid]
        if len(sel_ids) > 1 and tgt.target_id in sel_ids:
            return sel_ids
        return None

    def adjust_current_parameter(self, direction: int, fine: bool = False, coarse: bool = False) -> None:
        plugin = self.current_plugin
        param = self.current_parameter
        if not plugin or not param:
            self._announce_empty_parameters_or_chain()
            return
        tgt = self.current_target
        old_val = float(param.value)
        step = param.fine_step if fine else (param.step * 5.0 if coarse else param.step)
        new_val = max(param.min_value, min(param.max_value, round(old_val + direction * step, 3)))
        hit_min = direction < 0 and new_val <= param.min_value
        hit_max = direction > 0 and new_val >= param.max_value
        bm.update_plugin_param(
            bm.PluginParamUpdateRequest(
                layer=self.current_layer,
                instance_id=plugin.instance_id,
                param_id=param.id,
                value=new_val,
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=self._selected_line_ids_for_target(tgt),
            )
        )
        is_playing = bm.state.audio_engine.is_timeline_playing() or self.controller.is_currently_playing()
        if bm.state.audio_engine.is_timeline_playing():
            line_ref = str(tgt.target_id or "").split("::", 1)[0] if tgt.target_type in ("LINE", "TRACK") else None
            bm.state.audio_engine.refresh_active_playback_or_preview(self.controller.project, line_id=line_ref)
        self.sync_from_project()
        val_txt = f"{new_val:g} {param.unit}".strip()
        if is_playing:
            if hit_min:
                self.controller.announce(f"Limite mínimo: {val_txt}")
            elif hit_max:
                self.controller.announce(f"Limite máximo: {val_txt}")
            else:
                self.controller.silence_announcer()
        else:
            if hit_min:
                self.controller.announce(f"{val_txt} (mínimo)")
            elif hit_max:
                self.controller.announce(f"{val_txt} (máximo)")
            else:
                self.controller.announce(val_txt)

    def toggle_bypass(self) -> None:
        plugin = self.current_plugin
        if not plugin:
            self.controller.announce("Nenhum plugin selecionado.")
            return
        tgt = self.current_target
        resp = bm.bypass_plugin(
            bm.VstBypassRequest(
                layer=self.current_layer,
                instance_id=plugin.instance_id,
                bypassed=not plugin.bypassed,
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=self._selected_line_ids_for_target(tgt),
            )
        )
        self.sync_from_project()
        self.controller.announce(
            resp.get("spoken") or f"{plugin.name}: {'Bypass ativado' if plugin.bypassed else 'Plugin ativo'}"
        )

    def announce_gain_reduction_probe(self) -> None:
        resp = bm.probe_compression(bm.VstProbeCompressionRequest(layer=self.current_layer))
        self.controller.announce(resp.get("spoken") or "Sonda de redução de ganho executada.")

    def toggle_eq_band_solo(self) -> None:
        plugin = self.current_plugin
        param = self.current_parameter
        if not plugin or not param:
            return
        freq_val = param.value if ("hz" in (param.unit or "").lower() or param.category == "Frequências") else 1000.0
        if self.soloed_band_param_id == param.id:
            self.soloed_band_param_id = None
            self.sync_from_project()
            self.controller.announce(f"Solo de banda desativado em {param.name}. Espectro completo restaurado.")
        else:
            self.soloed_band_param_id = param.id
            resp = bm.probe_eq_solo(
                bm.VstProbeEqSoloRequest(
                    layer=self.current_layer,
                    freq_hz=float(max(40.0, min(16000.0, freq_val))),
                    q=3.0,
                )
            )
            self.sync_from_project()
            self.controller.announce(resp.get("spoken") or f"Solo de banda ativo em {param.name}.")

    def add_plugin_by_catalog_index(self, idx: int) -> None:
        catalog = self.controller.available_plugins
        if not catalog:
            self.controller.refresh_catalogs()
            catalog = self.controller.available_plugins
        if not catalog:
            return
        self.catalog_cursor_idx = idx % len(catalog)
        entry = catalog[self.catalog_cursor_idx]
        plugin_id = entry.get("id") or entry.get("plugin_id") or entry.get("name")
        tgt = self.current_target
        resp = bm.add_plugin_to_layer(
            bm.AddPluginRequest(
                layer=self.current_layer,
                plugin_id=str(plugin_id),
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=self._selected_line_ids_for_target(tgt),
            )
        )
        chain = self.current_chain
        self.selected_plugin_idx = max(0, len(chain) - 1)
        self.selected_param_idx = 0
        self._ensure_visible_category()
        self.sync_from_project()
        param = self.current_parameter
        params = self.filtered_parameters
        p_txt = (
            f" 1 de {len(params)}: {param.name}: {param.value:g} {param.unit}."
            if param
            else ""
        )
        base_msg = resp.get("spoken") or f"Plugin {entry.get('name')} inserido na cadeia."
        self.controller.announce(f"{base_msg}{p_txt} Delete remove.")

    def open_add_plugin_dropdown(self) -> None:
        catalog = self.controller.available_plugins
        if not catalog:
            self.controller.refresh_catalogs()
            catalog = self.controller.available_plugins
        items = [
            CycleDropdownItem(
                id=str(i),
                label=str(p.get("name") or p.get("plugin_name") or p.get("id")),
                description=str(p.get("description") or p.get("category") or ""),
                is_current=(i == self.catalog_cursor_idx),
            )
            for i, p in enumerate(catalog)
        ]
        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            title=f"Inserir Plugin do Catálogo ({len(items)} plugins DSP disponíveis) — Alvo: {self.current_target.label}",
            items=items,
            initial_selected_idx=self.catalog_cursor_idx,
            origin_element_id="vst-rack-focus-zone",
            origin_control=self.list_ctrl,
            on_select=lambda it: self.add_plugin_by_catalog_index(int(it.id)),
        )
        dlg.ShowModal()
        dlg.Destroy()

    def remove_current_plugin(self) -> None:
        plugin = self.current_plugin
        switched_from_label: Optional[str] = None
        if not plugin:
            inherited = find_inherited_active_target(self.available_targets, self.current_target, self.controller)
            if not inherited:
                self.controller.announce("Nenhum plugin na cadeia desta camada nem em camadas superiores para remover.")
                return
            switched_from_label = self.current_target.label
            inh_idx, _ = inherited
            self.selected_layer_idx = inh_idx
            self.selected_plugin_idx = 0
            self.selected_param_idx = 0
            self._ensure_visible_category()
            self.sync_from_project()
            plugin = self.current_plugin
            if not plugin:
                self.controller.announce("Nenhum plugin disponível para remover.")
                return

        tgt = self.current_target
        resp = bm.remove_plugin_from_layer(
            bm.VstRemovePluginRequest(
                layer=self.current_layer,
                instance_id=plugin.instance_id,
                active_panel="VST_RACK",
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=self._selected_line_ids_for_target(tgt),
            )
        )
        chain = self.current_chain
        self.selected_plugin_idx = max(0, min(self.selected_plugin_idx, len(chain) - 1)) if chain else 0
        self.selected_param_idx = 0
        self._ensure_visible_category()
        self.sync_from_project()
        base_msg = resp.get("spoken") or f"Plugin {plugin.name} removido."
        prefix = f"Alvo ajustado de {switched_from_label} para {tgt.label}. " if switched_from_label else ""
        if chain:
            next_p = self.current_plugin
            tail = f" Selecionado agora: {next_p.name} ({self.selected_plugin_idx + 1} de {len(chain)})." if next_p else ""
        else:
            tail = " Cadeia vazia neste alvo."
        self.controller.announce(f"{prefix}{base_msg}{tail}")

    def clear_current_chain(self) -> None:
        """Remove todos os plugins da cadeia do alvo atual (Ctrl+Delete / Ctrl+Shift+Delete)."""
        chain = self.current_chain
        if not chain:
            self.controller.announce("Nenhum plugin nesta camada para limpar.")
            return
        tgt = self.current_target
        removed_names: List[str] = []
        for plugin in list(reversed(chain)):
            bm.remove_plugin_from_layer(
                bm.VstRemovePluginRequest(
                    layer=self.current_layer,
                    instance_id=plugin.instance_id,
                    active_panel="VST_RACK",
                    target_type=tgt.target_type,
                    target_id=tgt.target_id,
                    speaker=tgt.speaker,
                    line_ids=self._selected_line_ids_for_target(tgt),
                )
            )
            removed_names.append(plugin.name)
        self.selected_plugin_idx = 0
        self.selected_param_idx = 0
        self.sync_from_project()
        self.controller.announce(
            f"{len(removed_names)} plugins removidos de {tgt.label}. Cadeia limpa (Ctrl+Z desfaz)."
        )

    def return_to_script_panel(self) -> None:
        frame = self.GetTopLevelParent()
        if hasattr(frame, "switch_to_panel"):
            frame.switch_to_panel("SCRIPT", announce=False)
            self.controller.announce("De volta ao Roteiro Vivo.")

    def reorder_current_plugin(self, direction: int) -> None:
        plugin = self.current_plugin
        if not plugin:
            self.controller.announce("Nenhum plugin selecionado para reordenar.")
            return
        tgt = self.current_target
        resp = bm.reorder_plugin_in_layer(
            bm.VstReorderPluginRequest(
                layer=self.current_layer,
                instance_id=plugin.instance_id,
                direction=direction,
                active_panel="VST_RACK",
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=self._selected_line_ids_for_target(tgt),
            )
        )
        if resp.get("ok") and "new_index" in resp:
            self.selected_plugin_idx = int(resp["new_index"])
        self.sync_from_project()
        if resp.get("spoken"):
            self.controller.announce(resp["spoken"])

    def reset_current_parameter(self, reset_all: bool = False) -> None:
        plugin = self.current_plugin
        if not plugin:
            self.controller.announce("Nenhum plugin selecionado.")
            return
        param = self.current_parameter
        if not reset_all and not param:
            self.controller.announce("Nenhum parâmetro selecionado para restaurar.")
            return
        tgt = self.current_target
        resp = bm.reset_plugin_param(bm.VstResetParamRequest(
            layer=self.current_layer, instance_id=plugin.instance_id,
            param_id=param.id if param else None, reset_all=reset_all, active_panel="VST_RACK",
            target_type=tgt.target_type, target_id=tgt.target_id, speaker=tgt.speaker,
            line_ids=self._selected_line_ids_for_target(tgt),
        ))
        self.sync_from_project()
        if resp.get("spoken"):
            self.controller.announce(resp["spoken"])

    def open_fx_presets_dialog(self, focus_save_input: bool = False) -> None:
        tgt = self.current_target
        dlg = FxChainPresetsDialog(
            parent=self, controller=self.controller, layer=self.current_layer,
            origin_element_id="vst-rack-focus-zone", origin_control=self.list_ctrl,
            focus_save_input=focus_save_input, target_type=tgt.target_type, target_id=tgt.target_id,
            line_ids=self._selected_line_ids_for_target(tgt),
        )
        dlg.ShowModal()
        spoken = getattr(dlg, "applied_spoken", None)
        dlg.Destroy()
        self.selected_plugin_idx, self.selected_param_idx = 0, 0
        self._ensure_visible_category()
        self.sync_from_project()
        schedule_safe_focus(self.list_ctrl)
        if spoken:
            self.controller.announce(spoken)

    def announce_parameter_details(self) -> None:
        tgt, plugin, param = self.current_target, self.current_plugin, self.current_parameter
        if not plugin or not param:
            self._announce_empty_parameters_or_chain()
            return
        params = self.filtered_parameters
        status = "Bypass ativado" if plugin.bypassed else "Ativo"
        unit_str = f" {param.unit}" if getattr(param, "unit", "") else ""
        cat_str = f", Categoria: {param.category}" if getattr(param, "category", "") else ""
        def_val = getattr(param, "default_value", None)
        def_str = f", Padrão: {def_val:g}{unit_str}" if isinstance(def_val, (int, float)) else ""
        pos_str = f" ({self.selected_param_idx + 1} de {len(params)})" if params else ""
        msg = (
            f"Alvo: {tgt.label}. Plugin: {plugin.name} ({status}). "
            f"Parâmetro: {param.name}, Valor atual: {param.value:g}{unit_str}{cat_str}{pos_str}, "
            f"Faixa: de {param.min_value:g} a {param.max_value:g}{def_str}."
        )
        self.controller.announce(msg)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
        if code == wx.WXK_TAB and not ctrl and not alt:
            event.Skip(); return
        if is_auto_repeat(event) and (alt or ctrl or code not in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT)):
            return

        if code == wx.WXK_SPACE and not alt:
            frame = self.GetTopLevelParent()
            if hasattr(frame, "script_panel") and hasattr(frame.script_panel, "trigger_contextual_space_playback"):
                frame.script_panel.trigger_contextual_space_playback(loop=shift, ctrl=ctrl)
                return
        if code == wx.WXK_ESCAPE and not ctrl and not alt:
            self.return_to_script_panel(); return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt:
            self.announce_parameter_details()
            return
        if code == wx.WXK_DELETE and not alt:
            if ctrl:
                self.clear_current_chain()
            else:
                self.remove_current_plugin()
            return
        if alt and not ctrl and code in (wx.WXK_UP, wx.WXK_DOWN):
            self.reorder_current_plugin(-1 if code == wx.WXK_UP else 1); return
        if code == ord("R") and not ctrl and not alt:
            self.reset_current_parameter(reset_all=shift); return
        if code == ord("P") and not ctrl and not alt:
            self.open_fx_presets_dialog(focus_save_input=shift); return

        if code == ord("L") and not alt:
            if ctrl:
                self.open_target_dropdown()
            else:
                self.cycle_target(-1 if shift else 1)
            return

        if code == wx.WXK_TAB and ctrl and not alt:
            self.open_plugin_chain_dropdown()
            return

        if code == ord("C") and not alt:
            if ctrl:
                self.open_category_dropdown()
            else:
                self.cycle_category(-1 if shift else 1)
            return

        if ord("0") <= code <= ord("5") and not ctrl and not alt and not shift:
            idx = code - ord("0")
            if idx < len(SEMANTIC_CATEGORIES):
                self.selected_category_idx = idx
                self.selected_param_idx = 0
                self.sync_from_project()
                self.announce_current_category()
            return

        if code in (wx.WXK_UP, wx.WXK_DOWN) and not ctrl and not alt:
            params = self.filtered_parameters
            if params:
                delta = -1 if code == wx.WXK_UP else 1
                self.selected_param_idx = max(0, min(len(params) - 1, self.selected_param_idx + delta))
                self.sync_from_project()
                self.announce_current_parameter()
            else:
                self._announce_empty_parameters_or_chain()
            return

        if code == wx.WXK_LEFT and not ctrl and not alt:
            self.adjust_current_parameter(-1, fine=shift); return
        if code == wx.WXK_RIGHT and not ctrl and not alt:
            self.adjust_current_parameter(1, fine=shift); return
        if code == wx.WXK_PAGEUP and not ctrl and not alt:
            self.adjust_current_parameter(1, coarse=True); return
        if code == wx.WXK_PAGEDOWN and not ctrl and not alt:
            self.adjust_current_parameter(-1, coarse=True); return

        if code in (wx.WXK_HOME, wx.WXK_END) and not ctrl and not alt:
            params = self.filtered_parameters
            if params:
                self.selected_param_idx = 0 if code == wx.WXK_HOME else len(params) - 1
                self.sync_from_project()
                self.announce_current_parameter()
            else:
                self._announce_empty_parameters_or_chain()
            return

        if code == ord("H") and not ctrl and not alt:
            self.announce_parameter_details(); return
        if code == ord("B") and shift and not ctrl and not alt:
            from backend.services.workstation_pro_service import toggle_ab_comparison_slot
            tgt = self.current_target
            res = toggle_ab_comparison_slot(self.controller.project, self.controller.audio_engine, f"VST:{tgt.target_type}:{tgt.target_id}", target_chain=self.current_chain)
            self.sync_from_project()
            self.controller.announce(res["spoken"])
            return
        if code == ord("B") and not ctrl and not alt:
            self.toggle_bypass(); return
        if code == ord("G") and not ctrl and not alt:
            self.announce_gain_reduction_probe(); return
        if code == ord("S") and not ctrl and not alt:
            self.toggle_eq_band_solo(); return

        if (code == ord("A") and not alt and not shift) or (code == wx.WXK_INSERT and not ctrl and not alt and not shift):
            self.open_add_plugin_dropdown()
            return

        event.Skip()

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        show_vst_context_menu(self)
