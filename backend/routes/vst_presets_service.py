# Role: service
from __future__ import annotations

import copy
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List

from backend.engine.fx_chain_presets_catalog import FACTORY_FX_CHAIN_PRESETS
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import PluginInstance, SpatialPreset, StemLayer
from backend.routes import get_app_state, live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    VstPresetApplyRequest,
    VstPresetDeleteRequest,
    VstPresetSaveRequest,
)
from backend.routes.vst_chain_resolver import (
    resolve_target_fx_chain,
    sync_line_fx_chain_to_selected_lines,
    sync_voice_fx_chain_from_bus,
)

logger = logging.getLogger(__name__)


def get_fx_presets_file() -> Path:
    return get_app_state().base_dir / "data" / "fx_chain_presets.json"


def load_all_fx_presets() -> List[Dict[str, Any]]:
    presets = [copy.deepcopy(p) for p in FACTORY_FX_CHAIN_PRESETS]
    f_path = get_fx_presets_file()
    if f_path.exists():
        try:
            raw = json.loads(f_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                state.project_service.kv_repo.replace_user_fx_presets(raw)
                f_path.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Falha ao migrar presets legados de %s: %s", f_path, exc)
    for item in state.project_service.kv_repo.list_user_fx_presets():
        item["factory"] = False
        presets.append(item)
    return presets


def save_user_fx_presets(user_presets: List[Dict[str, Any]]) -> None:
    f_path = get_fx_presets_file()
    if f_path.exists():
        f_path.unlink(missing_ok=True)
    state.project_service.kv_repo.replace_user_fx_presets(user_presets)


def save_vst_chain_preset_impl(req: VstPresetSaveRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": "A cadeia atual está vazia. Adicione pelo menos 1 plugin antes de salvar um preset."}

    clean_name = (req.name or "").strip()
    if not clean_name:
        return {"ok": False, "spoken": "Informe um nome para o preset de cadeia."}

    serialized_plugins: List[Dict[str, Any]] = [
        {
            "plugin_id": inst.plugin_id,
            "bypassed": inst.bypassed,
            "auto_gain_match": inst.auto_gain_match,
            "params": {p.id: p.value for p in inst.parameters},
        }
        for inst in chain
    ]

    all_current = load_all_fx_presets()
    user_list = [p for p in all_current if not p.get("factory")]
    preset_id = f"user.{uuid.uuid4().hex[:8]}"
    new_entry = {
        "id": preset_id,
        "name": clean_name,
        "description": (req.description or f"{len(serialized_plugins)} plugin(s) salvos de {desc}").strip(),
        "factory": False,
        "plugins": serialized_plugins,
    }
    user_list.append(new_entry)
    save_user_fx_presets(user_list)

    spoken = f"Preset de cadeia '{clean_name}' salvo com {len(serialized_plugins)} plugin(s)."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_SAVED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"preset_id": preset_id, "name": clean_name, "plugin_count": len(serialized_plugins)},
        }
    )
    return {"ok": True, "preset": new_entry, "presets": load_all_fx_presets(), "spoken": spoken}


def apply_vst_chain_preset_impl(req: VstPresetApplyRequest) -> Dict[str, Any]:
    chain, _desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None:
        return {"ok": False, "spoken": "Camada não encontrada."}

    presets = load_all_fx_presets()
    target = next((p for p in presets if p["id"] == req.preset_id or p["name"].lower() == req.preset_id.lower()), None)
    if not target:
        return {"ok": False, "spoken": "Preset de cadeia não encontrado."}

    new_instances: List[PluginInstance] = []
    for p_spec in target.get("plugins", []):
        pid = p_spec.get("plugin_id", "")
        if not pid:
            continue
        inst = state.audio_engine.vst_host.create_plugin_instance(pid)
        inst.bypassed = bool(p_spec.get("bypassed", False))
        default_agm = False if pid == ACOUSTIC_PAINTER_PLUGIN_ID else True
        inst.auto_gain_match = bool(p_spec.get("auto_gain_match", default_agm))
        param_overrides = p_spec.get("params", {}) or {}
        for param in inst.parameters:
            if param.id in param_overrides:
                param.value = max(param.min_value, min(param.max_value, float(param_overrides[param.id])))
        new_instances.append(inst)

    state.push_undo(f"Aplicação do preset de efeitos '{target['name']}'")
    if req.replace_existing:
        chain.clear()
        chain.extend(new_instances)
    else:
        chain.extend(new_instances)

    eff_layer = req.layer or StemLayer.VOICES
    target_spk = None
    t_type_up = str(req.target_type or "").strip().upper()
    is_chorus_stage_preset = str(target.get("id", "")).startswith("factory.spatial_chorus_") or any(
        p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID
        and any(pm.id == "chorus_spread_pct" and abs(float(pm.value)) > 1e-4 for pm in (p.parameters or []))
        for p in chain
    )
    if t_type_up == "LINE" and req.target_id:
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, req.target_id)
        if active_line is not None:
            active_line.fx_explicitly_set = True
            active_line.spatial_explicitly_set = True
            has_painter = any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain)
            if not has_painter:
                active_line.spatial_preset = SpatialPreset.CENTER_CLOSE
            for trk in active_line.voice_tracks:
                if is_chorus_stage_preset or not getattr(trk, "fx_explicitly_set", False):
                    if is_chorus_stage_preset:
                        trk.fx_chain = []
                        trk.fx_explicitly_set = False
                        trk.pan = 0.0
                    else:
                        trk.fx_explicitly_set = True
                        trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in chain]
                    trk.spatial_explicitly_set = True
                    if not has_painter:
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
        if req.line_ids:
            sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids, reset_explicit_tracks=False)
            if is_chorus_stage_preset:
                for lid in req.line_ids:
                    _, ln_extra = state.elevenlabs._find_line_and_scene(state.project, lid)
                    if ln_extra is not None:
                        for trk in ln_extra.voice_tracks:
                            trk.fx_chain = []
                            trk.fx_explicitly_set = False
                            trk.pan = 0.0
    elif t_type_up == "TRACK" and req.target_id and "::" in str(req.target_id):
        t_lid, t_tid = str(req.target_id).split("::", 1)
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, t_lid)
        if active_line is not None:
            for trk in active_line.voice_tracks:
                if trk.id == t_tid:
                    trk.fx_explicitly_set = True
                    trk.spatial_explicitly_set = True
                    if not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain):
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
                    break
    elif eff_layer == StemLayer.VOICES and t_type_up not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        target_spk = sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    spoken = f"Preset '{target['name']}' aplicado ({len(new_instances)} plugins ativos)."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_APPLIED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "preset_id": target["id"],
                "preset_name": target["name"],
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "target_type": req.target_type,
                "plugin_count": len(new_instances),
                "speaker": target_spk,
            },
        }
    )
    state.auto_save()
    return {"ok": True, "preset": target, "spoken": spoken, "project": state.project.model_dump()}


def delete_vst_chain_preset_impl(req: VstPresetDeleteRequest) -> Dict[str, Any]:
    all_current = load_all_fx_presets()
    target = next((p for p in all_current if p["id"] == req.preset_id), None)
    if not target:
        return {"ok": False, "spoken": "Preset não encontrado."}
    if target.get("factory"):
        return {"ok": False, "spoken": "Presets de fábrica não podem ser excluídos."}

    user_list = [p for p in all_current if not p.get("factory") and p["id"] != req.preset_id]
    save_user_fx_presets(user_list)
    spoken = f"Preset '{target['name']}' excluído."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"preset_id": req.preset_id, "name": target["name"]},
        }
    )
    return {"ok": True, "presets": load_all_fx_presets(), "spoken": spoken}
