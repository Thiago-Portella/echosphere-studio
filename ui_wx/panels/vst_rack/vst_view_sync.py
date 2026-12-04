# Role: controller
"""Construção de interface e sincronização de estado do Rack VST."""

from __future__ import annotations

import sys
from typing import Any, List, Optional, Tuple

import wx

SEMANTIC_CATEGORIES: List[str] = [
    "TODOS",
    "Principais",
    "Dinâmica",
    "Frequências",
    "Espaço",
    "Saída/Mix",
]


def _facade_wx() -> Any:
    facade = sys.modules.get("ui_wx.panels.vst_rack_panel")
    return getattr(facade, "wx", wx) if facade is not None else wx


def build_vst_rack_ui(panel: Any) -> None:
    """Constrói os controles Win32 nativos e vincula eventos do Rack VST."""
    wx_mod = _facade_wx()
    root_sizer = wx_mod.BoxSizer(wx_mod.VERTICAL)

    panel.lbl_header = wx_mod.StaticText(
        panel,
        label=(
            "Rack VST Acessível (L: Alvo | Ctrl+Tab: Plugin | Tab: Controles | "
            "A/Ctrl+A/Ins: Inserir | Del: Remover | Ctrl+Del: Limpar | Esc: Voltar | "
            "Alt+Setas: Reordenar | R: Reset | P: Presets | B: Bypass | G: Sonda GR | S: Solo EQ)"
        ),
    )
    root_sizer.Add(panel.lbl_header, 0, wx_mod.ALL | wx_mod.EXPAND, 6)

    bar_sizer = wx_mod.BoxSizer(wx_mod.HORIZONTAL)

    lbl_layer = wx_mod.StaticText(panel, label="&Alvo (L):")
    panel.choice_layer = wx_mod.Choice(panel, choices=[])
    panel.choice_layer.SetName("Alvo do Rack VST")

    lbl_plugin = wx_mod.StaticText(panel, label="&Plugin na Cadeia (Ctrl+Tab):")
    panel.choice_plugin = wx_mod.Choice(panel, choices=[])
    panel.choice_plugin.SetName("Plugin Selecionado na Cadeia")

    lbl_cat = wx_mod.StaticText(panel, label="Cate&goria (C / 0-5):")
    panel.choice_cat = wx_mod.Choice(panel, choices=SEMANTIC_CATEGORIES)
    panel.choice_cat.SetName("Categoria Semântica de Parâmetros")
    panel.choice_cat.SetSelection(0)

    panel.btn_bypass = wx_mod.Button(panel, label="&Bypass Auto-Gain (B)")
    panel.btn_probe = wx_mod.Button(panel, label="Sonda &GR (G)")
    panel.btn_presets = wx_mod.Button(panel, label="&Presets Cadeia (P)")
    panel.btn_remove = wx_mod.Button(panel, label="Re&mover Plugin (Del)")
    panel.btn_add = wx_mod.Button(panel, label="&Inserir Plugin (A)")

    bar_sizer.Add(lbl_layer, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.choice_layer, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 8)
    bar_sizer.Add(lbl_plugin, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.choice_plugin, 1, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 8)
    bar_sizer.Add(lbl_cat, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.choice_cat, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 8)
    bar_sizer.Add(panel.btn_bypass, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.btn_probe, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.btn_presets, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.btn_remove, 0, wx_mod.ALIGN_CENTER_VERTICAL | wx_mod.RIGHT, 4)
    bar_sizer.Add(panel.btn_add, 0, wx_mod.ALIGN_CENTER_VERTICAL)

    root_sizer.Add(bar_sizer, 0, wx_mod.EXPAND | wx_mod.LEFT | wx_mod.RIGHT | wx_mod.BOTTOM, 6)

    panel.list_ctrl = wx_mod.ListCtrl(
        panel,
        style=wx_mod.LC_REPORT | wx_mod.LC_SINGLE_SEL | wx_mod.BORDER_SUNKEN | wx_mod.WANTS_CHARS,
    )
    panel.list_ctrl.SetName("Parâmetros Semânticos do Plugin VST")
    panel.list_ctrl.InsertColumn(0, "Parâmetro", width=260)
    panel.list_ctrl.InsertColumn(1, "Valor Atual", width=160)
    panel.list_ctrl.InsertColumn(2, "Categoria Semântica", width=150)
    panel.list_ctrl.InsertColumn(3, "Faixa Operacional", width=180)
    panel.list_ctrl.InsertColumn(4, "Plugin", width=360)

    root_sizer.Add(panel.list_ctrl, 1, wx_mod.EXPAND | wx_mod.LEFT | wx_mod.RIGHT | wx_mod.BOTTOM, 6)
    panel.SetSizer(root_sizer)

    panel.choice_layer.Bind(wx_mod.EVT_CHOICE, panel._on_choice_layer)
    panel.choice_plugin.Bind(wx_mod.EVT_CHOICE, panel._on_choice_plugin)
    panel.choice_cat.Bind(wx_mod.EVT_CHOICE, panel._on_choice_cat)
    panel.btn_bypass.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.toggle_bypass())
    panel.btn_probe.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.announce_gain_reduction_probe())
    panel.btn_presets.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.open_fx_presets_dialog(focus_save_input=False))
    panel.btn_remove.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.remove_current_plugin())
    panel.btn_add.Bind(wx_mod.EVT_BUTTON, lambda _e: panel.open_add_plugin_dropdown())

    panel.list_ctrl.Bind(wx_mod.EVT_LIST_ITEM_SELECTED, panel._on_param_selected)
    panel.list_ctrl.Bind(wx_mod.EVT_KEY_DOWN, panel._on_key_down)
    panel.list_ctrl.Bind(wx_mod.EVT_CHAR, lambda e: e.Skip() if e.GetKeyCode() == wx_mod.WXK_TAB else None)
    panel.list_ctrl.Bind(wx_mod.EVT_CONTEXT_MENU, panel._on_context_menu)
    panel.list_ctrl.Bind(wx_mod.EVT_SET_FOCUS, panel._on_list_focus)


def build_vst_solo_context(panel: Any, plugin: Any) -> Optional[Tuple[str, str, str, str]]:
    """Identifica o contexto de propriedade (projeto, alvo e instância) do solo de banda ativo."""
    if plugin is None:
        return None
    proj = getattr(panel.controller, "project", None)
    proj_id = str(getattr(proj, "id", "") or "")
    tgt = panel.current_target
    tgt_type = str(getattr(tgt, "target_type", "") or "")
    tgt_id = str(getattr(tgt, "target_id", "") or "")
    inst_id = str(getattr(plugin, "instance_id", "") or "")
    return (proj_id, tgt_type, tgt_id, inst_id)


def _reconcile_soloed_band_state(panel: Any, plugin: Any) -> None:
    """Limpa soloed_band_param_id quando o projeto, alvo, instância ou parâmetro deixou de corresponder."""
    current_ctx = build_vst_solo_context(panel, plugin)
    prev_synced_ctx = getattr(panel, "_last_synced_vst_context", None)
    solo_ctx = getattr(panel, "_soloed_band_context", None)
    solo_param_id = getattr(panel, "soloed_band_param_id", None)
    if solo_param_id is not None:
        valid_param_ids = {p.id for p in (getattr(plugin, "parameters", None) or [])} if plugin is not None else set()
        context_changed = (
            current_ctx is None
            or (solo_ctx is not None and solo_ctx != current_ctx)
            or (prev_synced_ctx is not None and prev_synced_ctx != current_ctx)
        )
        if plugin is None or context_changed or solo_param_id not in valid_param_ids:
            panel.soloed_band_param_id = None
            panel._soloed_band_context = None
        elif solo_ctx is None:
            panel._soloed_band_context = current_ctx
    elif solo_ctx is not None:
        panel._soloed_band_context = None
    panel._last_synced_vst_context = current_ctx


def sync_vst_rack_from_project(panel: Any) -> None:
    """Sincroniza seletores de alvo, cadeia de plugins e tabela de parâmetros semânticos."""
    panel._updating_ui = True
    try:
        targets = panel.available_targets
        target_labels = [t.label for t in targets] if targets else ["[Bus] Vozes & Diálogos (VOICES)"]
        if panel.choice_layer.GetStrings() != target_labels:
            panel.choice_layer.Set(target_labels)
        panel.selected_layer_idx = max(0, min(len(targets) - 1, panel.selected_layer_idx)) if targets else 0
        panel.choice_layer.SetSelection(panel.selected_layer_idx)

        chain = panel.current_chain
        if chain:
            panel.selected_plugin_idx = max(0, min(len(chain) - 1, panel.selected_plugin_idx))
            plugin_labels = [
                f"{i + 1}. {p.name} ({'BYPASS' if p.bypassed else 'ATIVO'})"
                for i, p in enumerate(chain)
            ]
            panel.choice_plugin.Set(plugin_labels)
            panel.choice_plugin.SetSelection(panel.selected_plugin_idx)
        else:
            panel.selected_plugin_idx = 0
            panel.choice_plugin.Set(["(Cadeia vazia — pressione A, Ctrl+A ou Insert para inserir)"])
            panel.choice_plugin.SetSelection(0)

        panel.choice_cat.SetSelection(panel.selected_category_idx)

        plugin = panel.current_plugin
        _reconcile_soloed_band_state(panel, plugin)
        params = panel.filtered_parameters
        if panel.list_ctrl.GetItemCount() == len(params):
            for idx, p in enumerate(params):
                val_str = f"{p.value:g} {p.unit}".strip()
                if panel.soloed_band_param_id == p.id:
                    val_str += " [SOLO EQ ATIVO]"
                panel.list_ctrl.SetItem(idx, 0, p.name)
                panel.list_ctrl.SetItem(idx, 1, val_str)
                panel.list_ctrl.SetItem(idx, 2, p.category or "Principais")
                panel.list_ctrl.SetItem(idx, 3, f"{p.min_value:g} a {p.max_value:g} {p.unit}".strip())
                panel.list_ctrl.SetItem(idx, 4, plugin.name if plugin else "")
        else:
            panel.list_ctrl.DeleteAllItems()
            for idx, p in enumerate(params):
                row = panel.list_ctrl.InsertItem(idx, p.name)
                val_str = f"{p.value:g} {p.unit}".strip()
                if panel.soloed_band_param_id == p.id:
                    val_str += " [SOLO EQ ATIVO]"
                panel.list_ctrl.SetItem(row, 1, val_str)
                panel.list_ctrl.SetItem(row, 2, p.category or "Principais")
                panel.list_ctrl.SetItem(row, 3, f"{p.min_value:g} a {p.max_value:g} {p.unit}".strip())
                panel.list_ctrl.SetItem(row, 4, plugin.name if plugin else "")

        if params:
            panel.selected_param_idx = max(0, min(len(params) - 1, panel.selected_param_idx))
            if panel.list_ctrl.GetFirstSelected() != panel.selected_param_idx:
                panel.list_ctrl.Select(panel.selected_param_idx)
                panel.list_ctrl.Focus(panel.selected_param_idx)
    finally:
        panel._updating_ui = False


def select_vst_event_target(panel: Any, event_id: str, announce: bool = True) -> bool:
    """Seleciona diretamente um alvo de efeito sonoro ancorado na cena atual."""
    targets = panel.available_targets
    match_idx = next(
        (i for i, t in enumerate(targets) if t.target_type == "EVENT" and t.target_id == event_id),
        -1,
    )
    if match_idx < 0:
        return False
    panel.selected_layer_idx = match_idx
    panel.selected_plugin_idx = 0
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel._soloed_band_context = None
    panel.sync_from_project()
    if announce:
        panel.controller.announce(f"Rack VST focado no efeito ancorado: {panel.current_target.label}.")
    return True


def ensure_visible_category(panel: Any) -> Optional[str]:
    """Reseta filtro de categoria para TODOS quando o filtro atual não possui parâmetros no plugin ativo."""
    plugin = panel.current_plugin
    if plugin and panel.selected_category_idx != 0 and not panel.filtered_parameters and plugin.parameters:
        prev_cat = SEMANTIC_CATEGORIES[panel.selected_category_idx]
        panel.selected_category_idx = 0
        panel.selected_param_idx = 0
        return prev_cat
    return None
