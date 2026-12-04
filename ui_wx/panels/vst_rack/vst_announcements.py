# Role: controller
"""Anúncios de voz acessíveis para alvo, plugin, categoria e parâmetro no Rack VST."""

from __future__ import annotations

from typing import Any

from ui_wx.panels.vst_rack.vst_view_sync import SEMANTIC_CATEGORIES
from ui_wx.panels.vst_rack_targets import find_inherited_active_target
from ui_wx.script_text import clean_spoken_parameter_name


def announce_empty_parameters_or_chain(panel: Any) -> None:
    """Anuncia orientação contextual quando não há parâmetros filtrados ou plugins na cadeia."""
    plugin = panel.current_plugin
    if plugin:
        cat = SEMANTIC_CATEGORIES[panel.selected_category_idx]
        n_total = len(plugin.parameters or [])
        panel.controller.announce(
            f"Nenhum parâmetro na categoria {cat} para {plugin.name}. "
            f"Pressione 0 para ver todos os {n_total} parâmetros ou Ctrl+Tab para trocar de plugin."
        )
        return
    inherited = find_inherited_active_target(panel.available_targets, panel.current_target, panel.controller)
    if inherited:
        _, inh_tgt = inherited
        panel.controller.announce(
            f"Nenhum plugin nesta camada ({panel.current_target.label}), mas {inh_tgt.label} possui plugins ativos. "
            f"Pressione Delete para gerenciar ou remover da camada ativa, A para inserir aqui ou L para trocar de alvo."
        )
        return
    panel.controller.announce(
        "Cadeia de efeitos vazia nesta camada. Pressione A para inserir um plugin, P para presets ou Escape para voltar ao roteiro."
    )


def announce_current_target(panel: Any) -> None:
    """Anuncia o alvo ativo e o resumo da cadeia de plugins correspondente."""
    tgt = panel.current_target
    targets = panel.available_targets
    chain = panel.current_chain
    first_plugin = chain[0].name if chain else "Cadeia vazia"
    panel.controller.announce(
        f"Alvo do Rack VST: {tgt.label} ({panel.selected_layer_idx + 1} de {len(targets)}). "
        f"{len(chain)} plugins na cadeia. Atual: {first_plugin}"
    )


def announce_current_plugin(panel: Any) -> None:
    """Anuncia o plugin selecionado na cadeia e seu primeiro parâmetro visível."""
    plugin = panel.current_plugin
    chain = panel.current_chain
    if not plugin:
        panel._announce_empty_parameters_or_chain()
        return
    status = "Em Bypass" if plugin.bypassed else "Ativo"
    param = panel.current_parameter
    p_txt = f" {clean_spoken_parameter_name(param.name)}: {param.value:g} {param.unit}." if param else ""
    panel.controller.announce(
        f"Plugin {panel.selected_plugin_idx + 1} de {len(chain)}: {plugin.name} ({status}).{p_txt}"
    )


def announce_current_category(panel: Any) -> None:
    """Anuncia a categoria semântica selecionada e o primeiro parâmetro filtrado."""
    cat = SEMANTIC_CATEGORIES[panel.selected_category_idx]
    params = panel.filtered_parameters
    panel._last_announced_param_category = cat
    first = (
        f" {clean_spoken_parameter_name(params[0].name)}: {params[0].value:g} {params[0].unit}."
        if params
        else " Nenhum parâmetro nesta categoria."
    )
    panel.controller.announce(f"{cat} ({len(params)} parâmetros).{first}")


def announce_current_parameter(panel: Any) -> None:
    """Anuncia o parâmetro atual de forma enxuta, omitindo categoria repetida."""
    param = panel.current_parameter
    if not param:
        panel.controller.announce("Nenhum parâmetro disponível.")
        return
    clean_name = clean_spoken_parameter_name(param.name)
    val_txt = f"{param.value:g} {param.unit}".strip()
    solo_txt = " [Solo de Banda Ativo]" if panel.soloed_band_param_id == param.id else ""
    cat = param.category or "Principais"
    active_filter = SEMANTIC_CATEGORIES[panel.selected_category_idx]
    cat_txt = ""
    if active_filter == "TODOS" and cat != panel._last_announced_param_category:
        cat_txt = f", {cat}"
    panel._last_announced_param_category = cat
    panel.controller.announce(f"{clean_name}: {val_txt}{solo_txt}{cat_txt}")
