# Role: service
from __future__ import annotations

from typing import Any, Dict

from fastapi import HTTPException

from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import PluginInstance, SpatialPreset, StemLayer, VoiceCastMember
from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    PluginParamUpdateRequest,
    VstBypassRequest,
    VstRemovePluginRequest,
)
from backend.routes.vst_chain_resolver import (
    resolve_target_fx_chain,
    sync_line_fx_chain_to_selected_lines,
    sync_voice_fx_chain_from_bus,
)


def add_plugin_to_layer_impl(req: AddPluginRequest) -> Dict[str, Any]:
    target_t = str(req.target_type or "").upper()
    if target_t and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        raise HTTPException(status_code=400, detail=f"Invalid target_type: {req.target_type}")

    inst = state.audio_engine.vst_host.create_plugin_instance(req.plugin_id)

    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None and target_t in ("CHARACTER", "LINE", "TRACK", "EVENT", "BUS", "STEM"):
        raise HTTPException(status_code=404, detail=desc)

    state.push_undo("Adição de plugin na cadeia")
    if chain is not None:
        chain.append(inst)
        if target_t == "LINE" and req.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID:
            for act in state.project.acts:
                for scn in act.scenes:
                    for ln in scn.lines:
                        if ln.id == req.target_id:
                            ln.fx_explicitly_set = True
                            ln.spatial_explicitly_set = True
                            break
        if target_t == "LINE" and req.line_ids:
            sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
        state.audio_engine.invalidate_mix_cache()
        if target_t in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
            gain_note = "com Auto-Gain Match ativo." if inst.auto_gain_match else "com envelope e dinâmica preservados (Auto-Gain Match desativado)."
            extra_lbl = f" (+{len([l for l in (req.line_ids or []) if l and l != req.target_id])} selecionada(s))" if target_t == "LINE" and len([l for l in (req.line_ids or []) if l and l != req.target_id]) > 0 else ""
            spoken_t = f"Plugin '{inst.name}' adicionado em {desc}{extra_lbl} {gain_note}"
            state.telemetry.record_event({
                "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms, "summary": spoken_t,
                "details": {"target_type": target_t, "target_id": req.target_id, "instance_id": inst.instance_id, "plugin_id": inst.plugin_id, "plugin_name": inst.name, "line_ids": req.line_ids},
            })
            state.auto_save()
            return {"ok": True, "instance_id": inst.instance_id, "plugin_id": inst.plugin_id, "instance": inst.model_dump(), "project": state.project.model_dump(), "spoken": spoken_t}

    eff_layer = req.layer or StemLayer.VOICES
    if eff_layer in state.project.stems and inst not in state.project.stems[eff_layer].fx_chain:
        state.project.stems[eff_layer].fx_chain.append(inst)
    state.audio_engine.invalidate_mix_cache()

    target_spk = _propagate_added_voice_plugin(eff_layer, inst, req.speaker)
    spoken = (
        f"Plugin '{inst.name}' adicionado aos efeitos do personagem {target_spk} com Auto-Gain Match ativo."
        if target_spk
        else f"Plugin '{inst.name}' adicionado na {state.project.stems[eff_layer].name} com Auto-Gain Match ativo."
    )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": spoken,
            "details": {"layer": eff_layer.value, "instance_id": inst.instance_id, "plugin_id": inst.plugin_id, "plugin_name": inst.name, "speaker": target_spk},
        }
    )
    state.auto_save()
    return {"ok": True, "instance": inst.model_dump(), "project": state.project.model_dump(), "spoken": spoken}


def _propagate_added_voice_plugin(eff_layer: StemLayer, inst: PluginInstance, speaker: str | None) -> str | None:
    if eff_layer != StemLayer.VOICES:
        return None
    active_line = None
    if state.project.selected_line_id:
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
    if not active_line:
        _, active_line = state.audio_engine.find_line_by_cursor(state.project, state.project.cursor_ms)
    if not active_line and state.project.acts and state.project.acts[0].scenes and state.project.acts[0].scenes[0].lines:
        active_line = state.project.acts[0].scenes[0].lines[0]
    target_spk = None
    if active_line:
        target_spk = (speaker or active_line.last_generated_speaker or (active_line.speakers[0] if active_line.speakers else active_line.speaker)).strip().upper()
        primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
        primary_spk = primary_spk.strip().upper() if primary_spk else ""
        last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
        if (not active_line.speakers or len(active_line.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk) or (speaker and speaker.strip().upper() == (active_line.speaker or "").strip().upper()):
            active_line.fx_explicitly_set = True
            active_line.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
        target_track = next((t for t in active_line.voice_tracks if (t.speaker and t.speaker.strip().upper() == target_spk) or (t.id == active_line.active_track_id and not speaker)), None)
        if target_track is None and active_line.voice_tracks and not speaker:
            target_track = active_line.voice_tracks[0]
        if target_track:
            target_track.fx_explicitly_set = True
            target_track.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
    elif speaker:
        target_spk = speaker.strip().upper()
    if target_spk:
        cast = state.project.voice_cast.get(target_spk) or next((state.project.voice_cast[k] for k in state.project.voice_cast if k.upper() == target_spk), None)
        if not cast:
            cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
            state.project.voice_cast[target_spk] = cast
        cast.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
    return target_spk


def update_plugin_param_impl(req: PluginParamUpdateRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None:
        return {"ok": False, "spoken": f"Alvo não encontrado: {desc}."}
    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").strip().upper()
    for inst in chain:
        if inst.instance_id == req.instance_id:
            for p in inst.parameters:
                if p.id == req.param_id:
                    state.push_undo("Ajuste de parâmetro de plugin")
                    p.value = max(p.min_value, min(p.max_value, req.value))
                    if target_t == "LINE" and req.line_ids:
                        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
                    state.audio_engine.invalidate_mix_cache()
                    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
                        sync_voice_fx_chain_from_bus(chain, req.speaker)
                    spoken = f"{p.name}: {p.value} {p.unit}"
                    state.telemetry.record_event({
                        "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
                        "cursor_ms": state.project.cursor_ms, "summary": spoken,
                        "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "target_type": req.target_type, "instance_id": req.instance_id, "param_id": req.param_id, "value": p.value},
                    })
                    state.auto_save()
                    return {"ok": True, "project": state.project.model_dump(), "spoken": spoken}
    return {"ok": False, "spoken": "Parâmetro não encontrado."}


def bypass_plugin_impl(req: VstBypassRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "status": "error", "spoken": f"Nenhum plugin encontrado em {desc}."}
    target_inst = next((i for i in chain if i.instance_id == req.instance_id), None) if req.instance_id else (
        next((i for i in chain if i.plugin_id == req.plugin_id or req.plugin_id in i.instance_id), None) if req.plugin_id else None
    )
    if not target_inst and chain:
        target_inst = chain[0]
    if not target_inst:
        return {"ok": False, "status": "error", "spoken": "Nenhum plugin encontrado na cadeia para alternar bypass."}
    state.push_undo("Bypass de plugin")
    target_inst.bypassed = req.bypassed if req.bypassed is not None else (not target_inst.bypassed)
    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        sync_voice_fx_chain_from_bus(chain, req.speaker)
    state.audio_engine.invalidate_mix_cache()
    auto_gain_db = target_inst.compensation_gain_db if target_inst.auto_gain_match else 0.0
    spoken = f"Plugin '{target_inst.name}' em {desc}: {'BYPASS (Desligado)' if target_inst.bypassed else 'ATIVO (Ligado)'}."
    state.telemetry.record_event({
        "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": "VST_RACK",
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "plugin_id": target_inst.plugin_id, "instance_id": target_inst.instance_id, "bypassed": target_inst.bypassed, "target_type": req.target_type},
    })
    state.auto_save()
    return {"status": "ok", "ok": True, "instance_id": target_inst.instance_id, "bypassed": target_inst.bypassed, "auto_gain_db": auto_gain_db, "spoken": spoken, "project": state.project.model_dump()}


def remove_plugin_from_layer_impl(req: VstRemovePluginRequest) -> Dict[str, Any]:
    chain, desc = resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc} para remover."}
    target_idx = next((i for i, p in enumerate(chain) if p.instance_id == req.instance_id), -1) if req.instance_id else -1
    if target_idx < 0 and req.plugin_id:
        target_idx = next((i for i, p in enumerate(chain) if p.plugin_id == req.plugin_id), -1)
    if target_idx < 0:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia ativa."}
    removed_inst = chain[target_idx]
    state.push_undo(f"Remoção do plugin '{removed_inst.name}' da cadeia")
    chain.pop(target_idx)
    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        sync_voice_fx_chain_from_bus(chain, req.speaker)
    if removed_inst.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain):
        _reset_spatial_when_painter_removed(target_t, req.target_id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Plugin '{removed_inst.name}' removido da cadeia ({len(chain)} restante(s))." if chain else f"Plugin '{removed_inst.name}' removido. Cadeia de efeitos vazia."
    state.telemetry.record_event({
        "category": "VST_PLUGIN_REMOVED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer), "removed_instance_id": removed_inst.instance_id, "removed_plugin_id": removed_inst.plugin_id, "removed_name": removed_inst.name, "remaining_count": len(chain), "target_type": req.target_type},
    })
    state.auto_save()
    return {"ok": True, "instance_id": removed_inst.instance_id, "spoken": spoken, "project": state.project.model_dump()}


def _reset_spatial_when_painter_removed(t_type: str, target_id: str | None) -> None:
    if t_type in ("MASTER", "BUS", "STEM", "EVENT"):
        return
    if t_type == "CHARACTER" and target_id:
        t_key = target_id.strip().upper()
        cast_m = state.project.voice_cast.get(t_key) or next((v for k, v in state.project.voice_cast.items() if k.upper() == t_key), None)
        if cast_m is not None:
            cast_m.spatial_preset = SpatialPreset.CENTER_CLOSE
    elif t_type == "TRACK" and target_id and "::" in str(target_id):
        t_lid, t_tid = str(target_id).split("::", 1)
        _, t_ln = state.elevenlabs._find_line_and_scene(state.project, t_lid)
        if t_ln is not None:
            for trk in t_ln.voice_tracks:
                if trk.id == t_tid:
                    trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
    elif t_type in ("", "LINE") and (target_id or state.project.selected_line_id):
        target_lid = target_id if t_type == "LINE" and target_id else state.project.selected_line_id
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, target_lid or "")
        if active_line is not None:
            active_line.spatial_preset = SpatialPreset.CENTER_CLOSE
            for trk in active_line.voice_tracks:
                trk.fx_chain[:] = [p for p in (trk.fx_chain or []) if p.plugin_id != ACOUSTIC_PAINTER_PLUGIN_ID]
                trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
            for spk_name in (active_line.speakers or [active_line.speaker]):
                s_key = (spk_name or "").strip().upper()
                cast_m = state.project.voice_cast.get(s_key) or next((v for k, v in state.project.voice_cast.items() if k.upper() == s_key), None)
                if cast_m is not None and not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in (cast_m.fx_chain or [])):
                    cast_m.spatial_preset = SpatialPreset.CENTER_CLOSE
