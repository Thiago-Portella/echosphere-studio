# Role: controller
"""Ações de ajuste de parâmetro, bypass, sonda GR, solo de EQ e reset no Rack VST."""

from __future__ import annotations

import sys
from typing import Any, List, Optional

import backend.main as bm
from ui_wx.panels.vst_rack.vst_view_sync import build_vst_solo_context
from ui_wx.panels.vst_rack_targets import VstTargetItem


def _facade_bm() -> Any:
    facade = sys.modules.get("ui_wx.panels.vst_rack_panel")
    return getattr(facade, "bm", bm) if facade is not None else bm


def selected_line_ids_for_target(panel: Any, tgt: VstTargetItem) -> Optional[List[str]]:
    """Retorna a lista de IDs selecionados quando o alvo é LINE com seleção múltipla ativa."""
    if str(tgt.target_type or "").upper() != "LINE":
        return None
    sel_ids = [lid for lid in (getattr(panel.controller, "selected_line_ids", None) or []) if lid]
    if len(sel_ids) > 1 and tgt.target_id in sel_ids:
        return sel_ids
    return None


def adjust_current_parameter(panel: Any, direction: int, fine: bool = False, coarse: bool = False) -> None:
    """Ajusta o parâmetro atual com atualização em tempo real e silêncio cirúrgico durante reprodução."""
    plugin = panel.current_plugin
    param = panel.current_parameter
    if not plugin or not param:
        panel._announce_empty_parameters_or_chain()
        return
    bm_mod = _facade_bm()
    tgt = panel.current_target
    old_val = float(param.value)
    step = param.fine_step if fine else (param.step * 5.0 if coarse else param.step)
    new_val = max(param.min_value, min(param.max_value, round(old_val + direction * step, 3)))
    hit_min = direction < 0 and new_val <= param.min_value
    hit_max = direction > 0 and new_val >= param.max_value
    bm_mod.update_plugin_param(
        bm_mod.PluginParamUpdateRequest(
            layer=panel.current_layer,
            instance_id=plugin.instance_id,
            param_id=param.id,
            value=new_val,
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    is_playing = bm_mod.state.audio_engine.is_timeline_playing() or panel.controller.is_currently_playing()
    if bm_mod.state.audio_engine.is_timeline_playing():
        line_ref = str(tgt.target_id or "").split("::", 1)[0] if tgt.target_type in ("LINE", "TRACK") else None
        bm_mod.state.audio_engine.refresh_active_playback_or_preview(panel.controller.project, line_id=line_ref)
    panel.sync_from_project()
    val_txt = f"{new_val:g} {param.unit}".strip()
    if is_playing:
        if hit_min:
            panel.controller.announce(f"Limite mínimo: {val_txt}")
        elif hit_max:
            panel.controller.announce(f"Limite máximo: {val_txt}")
        else:
            panel.controller.silence_announcer()
    else:
        if hit_min:
            panel.controller.announce(f"{val_txt} (mínimo)")
        elif hit_max:
            panel.controller.announce(f"{val_txt} (máximo)")
        else:
            panel.controller.announce(val_txt)


def toggle_bypass(panel: Any) -> None:
    plugin = panel.current_plugin
    if not plugin:
        panel.controller.announce("Nenhum plugin selecionado.")
        return
    bm_mod = _facade_bm()
    tgt = panel.current_target
    resp = bm_mod.bypass_plugin(
        bm_mod.VstBypassRequest(
            layer=panel.current_layer,
            instance_id=plugin.instance_id,
            bypassed=not plugin.bypassed,
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    panel.sync_from_project()
    panel.controller.announce(
        resp.get("spoken") or f"{plugin.name}: {'Bypass ativado' if plugin.bypassed else 'Plugin ativo'}"
    )


def announce_gain_reduction_probe(panel: Any) -> None:
    bm_mod = _facade_bm()
    resp = bm_mod.probe_compression(bm_mod.VstProbeCompressionRequest(layer=panel.current_layer))
    panel.controller.announce(resp.get("spoken") or "Sonda de redução de ganho executada.")


def toggle_eq_band_solo(panel: Any) -> None:
    plugin = panel.current_plugin
    param = panel.current_parameter
    if not plugin or not param:
        return
    bm_mod = _facade_bm()
    freq_val = param.value if ("hz" in (param.unit or "").lower() or param.category == "Frequências") else 1000.0
    if panel.soloed_band_param_id == param.id:
        panel.soloed_band_param_id = None
        panel._soloed_band_context = None
        stop_fn = getattr(bm_mod, "transport_stop", None)
        if callable(stop_fn):
            stop_fn()
        elif hasattr(panel.controller, "audio_engine") and hasattr(panel.controller.audio_engine, "stop_playback"):
            panel.controller.audio_engine.stop_playback(panel.controller.project)
        panel.sync_from_project()
        panel.controller.announce(f"Solo de banda desativado em {param.name}. Espectro completo restaurado.")
    else:
        panel.soloed_band_param_id = param.id
        panel._soloed_band_context = build_vst_solo_context(panel, plugin)
        resp = bm_mod.probe_eq_solo(
            bm_mod.VstProbeEqSoloRequest(
                layer=panel.current_layer,
                freq_hz=float(max(40.0, min(16000.0, freq_val))),
                q=3.0,
            )
        )
        panel.sync_from_project()
        panel.controller.announce(resp.get("spoken") or f"Solo de banda ativo em {param.name}.")


def reset_current_parameter(panel: Any, reset_all: bool = False) -> None:
    plugin = panel.current_plugin
    if not plugin:
        panel.controller.announce("Nenhum plugin selecionado.")
        return
    param = panel.current_parameter
    if not reset_all and not param:
        panel.controller.announce("Nenhum parâmetro selecionado para restaurar.")
        return
    bm_mod = _facade_bm()
    tgt = panel.current_target
    resp = bm_mod.reset_plugin_param(
        bm_mod.VstResetParamRequest(
            layer=panel.current_layer,
            instance_id=plugin.instance_id,
            param_id=param.id if param else None,
            reset_all=reset_all,
            active_panel="VST_RACK",
            target_type=tgt.target_type,
            target_id=tgt.target_id,
            speaker=tgt.speaker,
            line_ids=panel._selected_line_ids_for_target(tgt),
        )
    )
    panel.sync_from_project()
    if resp.get("spoken"):
        panel.controller.announce(resp["spoken"])


def announce_parameter_details(panel: Any) -> None:
    tgt, plugin, param = panel.current_target, panel.current_plugin, panel.current_parameter
    if not plugin or not param:
        panel._announce_empty_parameters_or_chain()
        return
    params = panel.filtered_parameters
    status = "Bypass ativado" if plugin.bypassed else "Ativo"
    unit_str = f" {param.unit}" if getattr(param, "unit", "") else ""
    cat_str = f", Categoria: {param.category}" if getattr(param, "category", "") else ""
    def_val = getattr(param, "default_value", None)
    def_str = f", Padrão: {def_val:g}{unit_str}" if isinstance(def_val, (int, float)) else ""
    pos_str = f" ({panel.selected_param_idx + 1} de {len(params)})" if params else ""
    msg = (
        f"Alvo: {tgt.label}. Plugin: {plugin.name} ({status}). "
        f"Parâmetro: {param.name}, Valor atual: {param.value:g}{unit_str}{cat_str}{pos_str}, "
        f"Faixa: de {param.min_value:g} a {param.max_value:g}{def_str}."
    )
    panel.controller.announce(msg)
