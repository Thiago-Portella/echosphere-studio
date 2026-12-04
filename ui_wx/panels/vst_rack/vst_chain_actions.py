# Role: controller
"""Operações de mutação da cadeia de plugins e presets no Rack VST."""

from __future__ import annotations

import sys
from typing import Any, List, Optional

import backend.main as bm
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
from ui_wx.focus_guard import schedule_safe_focus
from ui_wx.panels.vst_rack_targets import find_inherited_active_target


def _facade_symbol(name: str, default: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.vst_rack_panel")
    return getattr(facade, name, default) if facade is not None else default


def add_plugin_by_catalog_index(panel: Any, idx: int) -> None:
    catalog = panel.controller.available_plugins
    if not catalog:
        panel.controller.refresh_catalogs()
        catalog = panel.controller.available_plugins
    if not catalog:
        return
    bm_mod = _facade_symbol("bm", bm)
    panel.catalog_cursor_idx = idx % len(catalog)
    entry = catalog[panel.catalog_cursor_idx]
    plugin_id = entry.get("id") or entry.get("plugin_id") or entry.get("name")
    tgt = panel.current_target
    resp = bm_mod.add_plugin_to_layer(
        bm_mod.AddPluginRequest(
            layer=panel.current_layer,
            plugin_id=str(plugin_id),
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    chain = panel.current_chain
    panel.selected_plugin_idx = max(0, len(chain) - 1)
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel._ensure_visible_category()
    panel.sync_from_project()
    param = panel.current_parameter
    params = panel.filtered_parameters
    p_txt = (
        f" 1 de {len(params)}: {param.name}: {param.value:g} {param.unit}."
        if param
        else ""
    )
    base_msg = resp.get("spoken") or f"Plugin {entry.get('name')} inserido na cadeia."
    panel.controller.announce(f"{base_msg}{p_txt} Delete remove.")


def open_add_plugin_dropdown(panel: Any) -> None:
    catalog = panel.controller.available_plugins
    if not catalog:
        panel.controller.refresh_catalogs()
        catalog = panel.controller.available_plugins
    items = [
        CycleDropdownItem(
            id=str(i),
            label=str(p.get("name") or p.get("plugin_name") or p.get("id")),
            description=str(p.get("description") or p.get("category") or ""),
            is_current=(i == panel.catalog_cursor_idx),
        )
        for i, p in enumerate(catalog)
    ]
    dd_cls = _facade_symbol("CycleDropdownDialog", CycleDropdownDialog)
    dlg = dd_cls(
        parent=panel.GetTopLevelParent(),
        controller=panel.controller,
        title=f"Inserir Plugin do Catálogo ({len(items)} plugins DSP disponíveis) — Alvo: {panel.current_target.label}",
        items=items,
        initial_selected_idx=panel.catalog_cursor_idx,
        origin_element_id="vst-rack-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=lambda it: panel.add_plugin_by_catalog_index(int(it.id)),
    )
    dlg.ShowModal()
    dlg.Destroy()


def remove_current_plugin(panel: Any) -> None:
    plugin = panel.current_plugin
    switched_from_label: Optional[str] = None
    if not plugin:
        inherited = find_inherited_active_target(panel.available_targets, panel.current_target, panel.controller)
        if not inherited:
            panel.controller.announce("Nenhum plugin na cadeia desta camada nem em camadas superiores para remover.")
            return
        switched_from_label = panel.current_target.label
        inh_idx, _ = inherited
        panel.selected_layer_idx = inh_idx
        panel.selected_plugin_idx = 0
        panel.selected_param_idx = 0
        panel.soloed_band_param_id = None
        panel._ensure_visible_category()
        panel.sync_from_project()
        plugin = panel.current_plugin
        if not plugin:
            panel.controller.announce("Nenhum plugin disponível para remover.")
            return

    bm_mod = _facade_symbol("bm", bm)
    tgt = panel.current_target
    resp = bm_mod.remove_plugin_from_layer(
        bm_mod.VstRemovePluginRequest(
            layer=panel.current_layer,
            instance_id=plugin.instance_id,
            active_panel="VST_RACK",
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    chain = panel.current_chain
    panel.selected_plugin_idx = max(0, min(panel.selected_plugin_idx, len(chain) - 1)) if chain else 0
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel._ensure_visible_category()
    panel.sync_from_project()
    base_msg = resp.get("spoken") or f"Plugin {plugin.name} removido."
    prefix = f"Alvo ajustado de {switched_from_label} para {tgt.label}. " if switched_from_label else ""
    if chain:
        next_p = panel.current_plugin
        tail = f" Selecionado agora: {next_p.name} ({panel.selected_plugin_idx + 1} de {len(chain)})." if next_p else ""
    else:
        tail = " Cadeia vazia neste alvo."
    panel.controller.announce(f"{prefix}{base_msg}{tail}")


def clear_current_chain(panel: Any) -> None:
    """Remove todos os plugins da cadeia do alvo atual (Ctrl+Delete / Ctrl+Shift+Delete)."""
    chain = panel.current_chain
    if not chain:
        panel.controller.announce("Nenhum plugin nesta camada para limpar.")
        return
    bm_mod = _facade_symbol("bm", bm)
    tgt = panel.current_target
    if hasattr(bm_mod, "clear_plugin_chain") and hasattr(bm_mod, "VstClearChainRequest"):
        resp = bm_mod.clear_plugin_chain(
            bm_mod.VstClearChainRequest(
                layer=panel.current_layer,
                active_panel="VST_RACK",
                target_type=tgt.target_type,
                target_id=tgt.target_id,
                speaker=tgt.speaker,
                line_ids=panel._selected_line_ids_for_target(tgt),
            )
        )
        removed_count = int(resp.get("removed_count", len(chain)))
        spoken = resp.get("spoken") or f"{removed_count} plugins removidos de {tgt.label}. Cadeia limpa (Ctrl+Z desfaz)."
    else:
        removed_count = 0
        for plugin in list(reversed(chain)):
            bm_mod.remove_plugin_from_layer(
                bm_mod.VstRemovePluginRequest(
                    layer=panel.current_layer,
                    instance_id=plugin.instance_id,
                    active_panel="VST_RACK",
                    target_type=tgt.target_type,
                    target_id=tgt.target_id,
                    speaker=tgt.speaker,
                    line_ids=panel._selected_line_ids_for_target(tgt),
                )
            )
            removed_count += 1
        spoken = f"{removed_count} plugins removidos de {tgt.label}. Cadeia limpa (Ctrl+Z desfaz)."
    panel.selected_plugin_idx = 0
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel.sync_from_project()
    panel.controller.announce(spoken)


def reorder_current_plugin(panel: Any, direction: int) -> None:
    plugin = panel.current_plugin
    if not plugin:
        panel.controller.announce("Nenhum plugin selecionado para reordenar.")
        return
    bm_mod = _facade_symbol("bm", bm)
    tgt = panel.current_target
    resp = bm_mod.reorder_plugin_in_layer(
        bm_mod.VstReorderPluginRequest(
            layer=panel.current_layer,
            instance_id=plugin.instance_id,
            direction=direction,
            active_panel="VST_RACK",
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    if resp.get("ok") and "new_index" in resp:
        panel.selected_plugin_idx = int(resp["new_index"])
    panel.sync_from_project()
    if resp.get("spoken"):
        panel.controller.announce(resp["spoken"])


def open_fx_presets_dialog(panel: Any, focus_save_input: bool = False) -> None:
    presets_cls = _facade_symbol("FxChainPresetsDialog", FxChainPresetsDialog)
    sched_focus = _facade_symbol("schedule_safe_focus", schedule_safe_focus)
    tgt = panel.current_target
    dlg = presets_cls(
        parent=panel,
        controller=panel.controller,
        layer=panel.current_layer,
        origin_element_id="vst-rack-focus-zone",
        origin_control=panel.list_ctrl,
        focus_save_input=focus_save_input,
        target_type=tgt.target_type,
        target_id=tgt.target_id,
        line_ids=panel._selected_line_ids_for_target(tgt),
    )
    dlg.ShowModal()
    spoken = getattr(dlg, "applied_spoken", None)
    dlg.Destroy()
    panel.selected_plugin_idx, panel.selected_param_idx = 0, 0
    panel.soloed_band_param_id = None
    panel._ensure_visible_category()
    panel.sync_from_project()
    sched_focus(panel.list_ctrl)
    if spoken:
        panel.controller.announce(spoken)
