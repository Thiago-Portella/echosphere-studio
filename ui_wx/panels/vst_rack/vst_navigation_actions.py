# Role: controller
"""Ciclagem de alvos, plugins, categorias e menus dropdown pesquisáveis do Rack VST."""

from __future__ import annotations

import sys
from typing import Any, Callable, List, Optional

from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.panels.vst_rack.vst_view_sync import SEMANTIC_CATEGORIES


def _facade_dropdown_cls() -> Any:
    facade = sys.modules.get("ui_wx.panels.vst_rack_panel")
    return getattr(facade, "CycleDropdownDialog", CycleDropdownDialog) if facade is not None else CycleDropdownDialog


def _show_cycle_dropdown(
    panel: Any,
    title: str,
    items: List[CycleDropdownItem],
    initial_idx: int,
    on_select: Callable[[CycleDropdownItem], None],
) -> None:
    dd_cls = _facade_dropdown_cls()
    dlg = dd_cls(
        parent=panel.GetTopLevelParent(),
        controller=panel.controller,
        title=title,
        items=items,
        initial_selected_idx=initial_idx,
        origin_element_id="vst-rack-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=on_select,
    )
    dlg.ShowModal()
    dlg.Destroy()


def cycle_target(panel: Any, direction: int) -> None:
    targets = panel.available_targets
    n = len(targets) if targets else 1
    panel.selected_layer_idx = (panel.selected_layer_idx + direction) % n
    panel.selected_plugin_idx = 0
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel._last_announced_param_category = None
    panel._ensure_visible_category()
    panel.sync_from_project()
    panel.announce_current_target()


def open_target_dropdown(panel: Any) -> None:
    targets = panel.available_targets
    items = [
        CycleDropdownItem(
            id=str(i),
            label=tgt.label,
            description=tgt.description,
            is_current=(i == panel.selected_layer_idx),
        )
        for i, tgt in enumerate(targets)
    ]

    def _on_sel(it: CycleDropdownItem) -> None:
        panel.selected_layer_idx = int(it.id)
        panel.selected_plugin_idx = 0
        panel.selected_param_idx = 0
        panel.soloed_band_param_id = None
        panel._last_announced_param_category = None
        panel._ensure_visible_category()
        panel.sync_from_project()
        panel.announce_current_target()

    _show_cycle_dropdown(panel, "Alvo do Rack VST (Ctrl+L)", items, panel.selected_layer_idx, _on_sel)


def set_target(
    panel: Any,
    target_type: str,
    target_id: Optional[str] = None,
    select_plugin_id: Optional[str] = None,
    announce: bool = True,
) -> bool:
    """Seleciona programaticamente um alvo (BUS, CHARACTER, LINE, EVENT, MASTER)."""
    panel.sync_from_project()
    for idx, t in enumerate(panel.available_targets):
        if t.target_type.upper() == target_type.upper() and (target_id is None or str(t.target_id) == str(target_id)):
            panel.selected_layer_idx, panel.selected_plugin_idx, panel.selected_param_idx = idx, 0, 0
            panel.soloed_band_param_id = None
            panel._last_announced_param_category = None
            panel._ensure_visible_category()
            panel.sync_from_project()
            if select_plugin_id:
                chain = panel.current_chain
                found_p = next((i for i, p in enumerate(chain) if p.plugin_id == select_plugin_id), None)
                if found_p is not None:
                    panel.selected_plugin_idx = found_p
                else:
                    cat_idx = next(
                        (i for i, c in enumerate(panel.controller.available_plugins or []) if c.get("plugin_id") == select_plugin_id),
                        None,
                    )
                    if cat_idx is not None:
                        panel.catalog_cursor_idx = cat_idx
                panel._ensure_visible_category()
                panel.sync_from_project()
            if announce:
                panel.announce_current_target()
            return True
    return False


def cycle_plugin(panel: Any, direction: int) -> None:
    chain = panel.current_chain
    if not chain:
        panel.controller.announce("Cadeia vazia. Pressione A, Ctrl+A ou Insert para inserir um plugin.")
        return
    panel.selected_plugin_idx = (panel.selected_plugin_idx + direction) % len(chain)
    panel.selected_param_idx = 0
    panel.soloed_band_param_id = None
    panel._last_announced_param_category = None
    panel._ensure_visible_category()
    panel.sync_from_project()
    panel.announce_current_plugin()


def open_plugin_chain_dropdown(panel: Any) -> None:
    chain = panel.current_chain
    if not chain:
        panel.controller.announce("Cadeia vazia. Pressione A, Ctrl+A ou Insert para inserir um plugin.")
        return
    items = [
        CycleDropdownItem(
            id=str(i),
            label=f"{i + 1}. {p.name}",
            description="Em Bypass" if p.bypassed else "Ativo",
            is_current=(i == panel.selected_plugin_idx),
        )
        for i, p in enumerate(chain)
    ]

    def _on_sel(it: CycleDropdownItem) -> None:
        panel.selected_plugin_idx = int(it.id)
        panel.selected_param_idx = 0
        panel.soloed_band_param_id = None
        panel._last_announced_param_category = None
        panel._ensure_visible_category()
        panel.sync_from_project()
        panel.announce_current_plugin()

    _show_cycle_dropdown(panel, "Plugin na Cadeia (Ctrl+Tab)", items, panel.selected_plugin_idx, _on_sel)


def cycle_category(panel: Any, direction: int) -> None:
    panel.selected_category_idx = (panel.selected_category_idx + direction) % len(SEMANTIC_CATEGORIES)
    panel.selected_param_idx = 0
    panel._last_announced_param_category = None
    panel.sync_from_project()
    panel.announce_current_category()


def open_category_dropdown(panel: Any) -> None:
    items = [
        CycleDropdownItem(
            id=str(i),
            label=cat,
            is_current=(i == panel.selected_category_idx),
        )
        for i, cat in enumerate(SEMANTIC_CATEGORIES)
    ]

    def _on_sel(it: CycleDropdownItem) -> None:
        panel.selected_category_idx = int(it.id)
        panel.selected_param_idx = 0
        panel._last_announced_param_category = None
        panel.sync_from_project()
        panel.announce_current_category()

    _show_cycle_dropdown(panel, "Categoria Semântica (Ctrl+C)", items, panel.selected_category_idx, _on_sel)
