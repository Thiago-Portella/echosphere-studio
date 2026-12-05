# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.models.project import StemLayer
from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    PluginParamUpdateRequest,
    VstBypassRequest,
    VstClearChainRequest,
    VstProbeCompressionRequest,
    VstProbeEqSoloRequest,
    VstRemovePluginRequest,
    VstReorderPluginRequest,
    VstResetParamRequest,
)
from backend.routes.vst_chain_resolver import (
    resolve_target_fx_chain,
    sync_line_fx_chain_to_selected_lines,
    sync_voice_fx_chain_from_bus,
)
from backend.routes.vst_plugins_service import (
    _reset_spatial_when_painter_removed,
    add_plugin_to_layer_impl,
    bypass_plugin_impl,
    remove_plugin_from_layer_impl,
    update_plugin_param_impl,
)
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.routes.vst_probe_service import probe_compression_impl, probe_eq_solo_impl

router = APIRouter()


@router.post("/api/vst/add")
def add_plugin_to_layer(req: AddPluginRequest) -> Dict[str, Any]:
    return add_plugin_to_layer_impl(req)


@router.post("/api/vst/param")
def update_plugin_param(req: PluginParamUpdateRequest) -> Dict[str, Any]:
    return update_plugin_param_impl(req)


@router.post("/api/vst/bypass")
def bypass_plugin(req: VstBypassRequest) -> Dict[str, Any]:
    return bypass_plugin_impl(req)


@router.post("/api/vst/probe-compression")
def probe_compression(req: VstProbeCompressionRequest = VstProbeCompressionRequest()) -> Dict[str, Any]:
    return probe_compression_impl(req)


@router.post("/api/vst/probe-eq-solo")
def probe_eq_solo(req: VstProbeEqSoloRequest) -> Dict[str, Any]:
    return probe_eq_solo_impl(req)


@router.post("/api/vst/remove")
def remove_plugin_from_layer(req: VstRemovePluginRequest) -> Dict[str, Any]:
    return remove_plugin_from_layer_impl(req)


@router.post("/api/vst/clear-chain")
def clear_plugin_chain(req: VstClearChainRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "removed_count": 0, "spoken": f"Nenhum plugin em {desc} para limpar."}
    had_painter = any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain)
    removed_names = [p.name for p in chain]
    state.push_undo(f"Limpeza da cadeia de efeitos em {desc}")
    chain.clear()
    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        sync_voice_fx_chain_from_bus(chain, req.speaker)
    if had_painter:
        _reset_spatial_when_painter_removed(target_t, req.target_id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"{len(removed_names)} plugins removidos de {desc}. Cadeia limpa (Ctrl+Z desfaz)."
    state.telemetry.record_event({
        "category": "VST_CHAIN_CLEARED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "removed_count": len(removed_names), "target_type": req.target_type},
    })
    state.auto_save()
    return {"ok": True, "removed_count": len(removed_names), "removed_names": removed_names, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/vst/reorder")
def reorder_plugin_in_layer(req: VstReorderPluginRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc} para reordenar."}

    idx = next((i for i, p in enumerate(chain) if p.instance_id == req.instance_id), -1)
    if idx < 0:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia."}

    new_idx = idx + req.direction
    if new_idx < 0 or new_idx >= len(chain):
        return {"ok": False, "spoken": "Não é possível mover o plugin além dos limites da cadeia."}

    state.push_undo(f"Reordenação do plugin na cadeia {desc}")
    inst = chain.pop(idx)
    chain.insert(new_idx, inst)

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    spoken = f"Plugin '{inst.name}' movido para a posição {new_idx + 1} de {len(chain)}."
    state.telemetry.record_event(
        {
            "category": "VST_REORDERED", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": spoken,
            "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "instance_id": req.instance_id, "old_index": idx, "new_index": new_idx, "target_type": req.target_type},
        }
    )
    state.auto_save()
    return {"ok": True, "instance_id": req.instance_id, "new_index": new_idx, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/vst/reset-param")
def reset_plugin_param(req: VstResetParamRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc}."}

    target_inst = next((p for p in chain if p.instance_id == req.instance_id), None)
    if not target_inst:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia."}

    default_inst = state.audio_engine.vst_host.create_plugin_instance(target_inst.plugin_id)
    default_map = {p.id: p.value for p in default_inst.parameters}

    if req.reset_all or not req.param_id:
        state.push_undo(f"Reset de todos os parâmetros do plugin '{target_inst.name}'")
        for p in target_inst.parameters:
            if p.id in default_map:
                p.value = default_map[p.id]
        spoken = f"Todos os parâmetros de '{target_inst.name}' restaurados para o padrão de fábrica."
    else:
        target_param = next((p for p in target_inst.parameters if p.id == req.param_id), None)
        if not target_param:
            return {"ok": False, "spoken": "Parâmetro não encontrado no plugin."}
        def_val = default_map.get(target_param.id, (target_param.min_value + target_param.max_value) / 2.0)
        state.push_undo(f"Reset do parâmetro '{target_param.name}' no plugin '{target_inst.name}'")
        target_param.value = def_val
        spoken = f"{target_param.name} restaurado para o padrão ({target_param.value} {target_param.unit}).".strip()

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    state.telemetry.record_event(
        {
            "category": "VST_PARAM_RESET", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": spoken,
            "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "instance_id": req.instance_id, "param_id": req.param_id, "reset_all": req.reset_all, "target_type": req.target_type},
        }
    )
    state.auto_save()
    return {"ok": True, "spoken": spoken, "project": state.project.model_dump()}
