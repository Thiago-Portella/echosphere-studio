# Role: service
from __future__ import annotations

import base64
import io
from typing import List, Optional, Tuple

import numpy as np
import soundfile as sf

from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import PluginInstance, SpatialPreset, StemBusConfig, StemLayer
from backend.routes import live_state as state


def resolve_target_fx_chain(
    target_type: Optional[str],
    target_id: Optional[str],
    layer: Optional[StemLayer] = None,
) -> Tuple[Optional[List[PluginInstance]], str]:
    tt = str(target_type or "").strip().upper()
    if tt == "MASTER":
        return state.project.master_fx_chain, "MASTER"
    if tt in ("BUS", "STEM"):
        eff_layer = layer
        if eff_layer is None and target_id:
            for sl in StemLayer:
                if sl.value.upper() == str(target_id).strip().upper() or sl.name.upper() == str(target_id).strip().upper():
                    eff_layer = sl
                    break
            if eff_layer is None:
                return None, f"Camada {target_id} não encontrada"
        eff_layer = eff_layer or StemLayer.VOICES
        bus = state.project.stems.get(eff_layer) or state.project.stems.get(eff_layer.value)
        if bus is None:
            bus = StemBusConfig(layer=eff_layer, name=f"Camada {eff_layer.value}")
            state.project.stems[eff_layer] = bus
        return bus.fx_chain, f"Camada {eff_layer.value}"
    if tt == "CHARACTER":
        if target_id and target_id in state.project.voice_cast:
            return state.project.voice_cast[target_id].fx_chain, f"Personagem {target_id}"
        found = next((c for k, c in state.project.voice_cast.items() if k.upper() == str(target_id).upper()), None)
        if found:
            return found.fx_chain, f"Personagem {found.speaker}"
        return None, "Personagem não encontrado"
    if tt == "LINE":
        for act in state.project.acts:
            for scn in act.scenes:
                for ln in scn.lines:
                    if ln.id == target_id:
                        return ln.fx_chain, f"Fala {ln.id}"
        return None, "Fala não encontrada"
    if tt == "TRACK":
        raw_id = str(target_id or "")
        if "::" not in raw_id:
            return None, "Faixa não encontrada"
        line_id, track_id = raw_id.split("::", 1)
        _, ln = state.elevenlabs._find_line_and_scene(state.project, line_id)
        if ln is None:
            return None, "Fala não encontrada"
        trk = next((t for t in ln.voice_tracks if t.id == track_id), None)
        if trk is None:
            return None, "Faixa não encontrada"
        if not getattr(trk, "fx_explicitly_set", False):
            if not trk.fx_chain and ln.fx_chain:
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in ln.fx_chain]
            trk.fx_explicitly_set = True
        return trk.fx_chain, f"Faixa {trk.label} ({ln.speaker})"
    if tt == "EVENT":
        for act in state.project.acts:
            for scn in act.scenes:
                for ev in scn.scene_events:
                    if ev.id == target_id:
                        return ev.fx_chain, f"Evento {ev.id}"
        return None, "Evento não encontrado"
    if tt and tt not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        return None, "UNKNOWN_TARGET"
    eff_layer = layer or StemLayer.VOICES
    bus = state.project.stems.get(eff_layer)
    if bus:
        return bus.fx_chain, f"Camada {eff_layer.value}"
    return None, "Camada não encontrada"


def sync_line_fx_chain_to_selected_lines(
    primary_line_id: Optional[str],
    line_ids: Optional[List[str]],
    reset_explicit_tracks: bool = False,
) -> int:
    """Propaga a cadeia de efeitos de `primary_line_id` para as demais falas selecionadas em `line_ids`."""
    if not primary_line_id or not line_ids:
        return 0
    _, primary_ln = state.elevenlabs._find_line_and_scene(state.project, primary_line_id)
    if primary_ln is None:
        return 0
    has_painter = any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in primary_ln.fx_chain)
    synced_extra = 0
    for lid in line_ids:
        if not lid or lid == primary_ln.id:
            continue
        _, ln = state.elevenlabs._find_line_and_scene(state.project, lid)
        if ln is None:
            continue
        ln.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in primary_ln.fx_chain]
        ln.fx_explicitly_set = True
        ln.spatial_explicitly_set = has_painter or bool(primary_ln.spatial_explicitly_set)
        if not has_painter:
            ln.spatial_preset = SpatialPreset.CENTER_CLOSE
        for trk in ln.voice_tracks:
            if reset_explicit_tracks or not getattr(trk, "fx_explicitly_set", False):
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in primary_ln.fx_chain]
                if reset_explicit_tracks:
                    trk.fx_explicitly_set = True
                if not has_painter:
                    trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
        synced_extra += 1
    return synced_extra


def sync_voice_fx_chain_from_bus(
    bus_chain: List[PluginInstance],
    speaker: Optional[str] = None,
) -> Optional[str]:
    """Sincroniza a cadeia de plugins (fx_chain) do personagem/fala ativa quando a camada é VOICES."""
    active_line = None
    if state.project.selected_line_id:
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
    target_spk = None
    if active_line:
        target_spk = (
            speaker
            or active_line.last_generated_speaker
            or (active_line.speakers[0] if active_line.speakers else active_line.speaker)
        ).strip().upper()
        primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
        primary_spk = primary_spk.strip().upper() if primary_spk else ""
        last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
        if (not active_line.speakers or len(active_line.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
            active_line.fx_explicitly_set = True
            active_line.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
        for trk in active_line.voice_tracks:
            if not speaker or (trk.speaker and trk.speaker.strip().upper() == target_spk):
                trk.fx_explicitly_set = True
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
        cast = state.project.voice_cast.get(target_spk)
        if not cast:
            found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            cast.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
    elif speaker:
        target_spk = speaker.strip().upper()
        cast = state.project.voice_cast.get(target_spk)
        if not cast:
            found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            cast.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
    return target_spk


def audio_to_b64_wav(audio: np.ndarray, sr: int = 44100) -> str:
    buf = io.BytesIO()
    if audio.ndim == 1:
        stereo = np.column_stack([audio, audio]).astype(np.float32)
    else:
        stereo = audio.astype(np.float32)
    sf.write(buf, np.clip(stereo, -1.0, 1.0), sr, format="WAV", subtype="PCM_16")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")
