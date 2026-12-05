# Role: controller
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
from fastapi import APIRouter

from backend.engine.spatial_stack_policy import resolve_effective_spatial_preset
from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import (
    LineChorusAlignRequest,
    LineTrackDeleteRequest,
    LineTrackGainRequest,
    LineTrackModeRequest,
    LineTrackPanRequest,
    LineTrackPreviewRequest,
    LineTrackPrimaryRequest,
    LineTrackToggleRequest,
    ScriptAdjustVolumeRequest,
)
from backend.routes.track_pan_service import set_voice_track_pan_impl
from backend.routes.volume_character_service import (
    adjust_script_volume_impl,
    set_voice_track_gain_impl,
)

router = APIRouter()


@router.post("/api/lines/tracks/toggle")
@router.post("/api/script/lines/{line_id}/tracks/{track_id}/toggle")
def toggle_voice_track(
    req: Optional[LineTrackToggleRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    enabled_val = req.enabled if req else None
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Alternância da faixa '{target_track.label}' na fala de {line.speaker}")
    line.toggle_track_enabled(target_track.id, enabled=enabled_val)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa {target_track.label} {'ativada' if target_track.enabled else 'desativada'}."
    state.telemetry.record_event({
        "category": "VOICE_TRACK_TOGGLED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "track_id": target_track.id, "enabled": target_track.enabled, "is_multi_track": line.is_multi_track},
    })
    state.auto_save()
    return {"ok": True, "track_id": target_track.id, "enabled": target_track.enabled, "is_multi_track": line.is_multi_track, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/lines/tracks/primary")
@router.post("/api/script/lines/{line_id}/tracks/{track_id}/select")
def set_primary_voice_track(
    req: Optional[LineTrackPrimaryRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Definição de faixa principal '{target_track.label}' na fala de {line.speaker}")
    line.set_active_track(target_track.id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa {target_track.label} definida como principal na fala de {line.speaker}."
    state.telemetry.record_event({
        "category": "VOICE_TRACK_PRIMARY_SET", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "track_id": target_track.id, "active_track_id": line.active_track_id, "is_multi_track": line.is_multi_track},
    })
    state.auto_save()
    return {"ok": True, "track_id": target_track.id, "active_track_id": line.active_track_id, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/lines/tracks/mode")
@router.post("/api/script/lines/{line_id}/mode")
def set_voice_track_mode(
    req: Optional[LineTrackModeRequest] = None,
    line_id: Optional[str] = None,
    take_mode: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    mode_val = (req.take_mode if req else None) or (req.mode if req else None) or take_mode or "SIMULTANEOUS"
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Alteração de modo de faixas na fala de {line.speaker}")
    is_multi = str(mode_val).upper() in ("SIMULTANEOUS", "LAYERS")
    line.is_multi_track = is_multi
    if not is_multi:
        active_id = line.active_track_id or (line.voice_tracks[0].id if line.voice_tracks else None)
        for t in line.voice_tracks:
            t.enabled = (t.id == active_id)
    else:
        for t in line.voice_tracks:
            t.enabled = True
    state.audio_engine.invalidate_mix_cache()
    spoken = (
        f"Modo de faixas alterado para Camadas Simultâneas ({len(line.voice_tracks)} ativas)."
        if is_multi
        else "Modo de faixas alterado para Take Exclusivo."
    )
    state.telemetry.record_event({
        "category": "VOICE_TRACK_MODE_CHANGED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "take_mode": line.take_mode, "is_multi_track": line.is_multi_track},
    })
    state.auto_save()
    return {"ok": True, "take_mode": line.take_mode, "is_multi_track": line.is_multi_track, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/lines/tracks/gain")
def set_voice_track_gain(req: LineTrackGainRequest) -> Dict[str, Any]:
    return set_voice_track_gain_impl(req)


@router.post("/api/script/adjust-volume")
def adjust_script_volume(req: ScriptAdjustVolumeRequest) -> Dict[str, Any]:
    return adjust_script_volume_impl(req)


@router.post("/api/lines/tracks/pan")
def set_voice_track_pan(req: LineTrackPanRequest) -> Dict[str, Any]:
    return set_voice_track_pan_impl(req)


@router.post("/api/lines/tracks/delete")
@router.delete("/api/script/lines/{line_id}/tracks/{track_id}")
def delete_voice_track(
    req: Optional[LineTrackDeleteRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    if len(line.voice_tracks) <= 1:
        return {"ok": False, "spoken": "Não é possível excluir a única faixa de voz da fala.", "project": state.project.model_dump()}
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    track_label = target_track.label
    state.push_undo(f"Exclusão da faixa de voz '{track_label}' na fala de {line.speaker}")
    line.remove_voice_track(target_track.id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa de voz {track_label} removida da fala de {line.speaker}."
    state.telemetry.record_event({
        "category": "VOICE_TRACK_REMOVED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "track_id": tid, "remaining_tracks": len(line.voice_tracks)},
    })
    state.auto_save()
    return {"ok": True, "track_id": tid, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/lines/tracks/preview")
def preview_voice_track(req: LineTrackPreviewRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": ""}
    target_track = next((t for t in line.voice_tracks if t.id == req.track_id), None)
    if not target_track:
        return {"ok": False, "spoken": ""}
    track_audio = target_track.audio_file_path or getattr(target_track, "audio_path", None)
    if track_audio:
        raw = state.audio_engine._load_wav_cached(track_audio)
        if raw is not None and raw.size > 0:
            raw = np.nan_to_num(raw, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
            track_chain = getattr(target_track, "fx_chain", None) or getattr(line, "fx_chain", None) or []
            if track_chain:
                res = state.audio_engine.vst_host.process_chain_with_auto_gain(raw, track_chain)
                raw = res[0] if isinstance(res, tuple) else res
            preset = resolve_effective_spatial_preset(target_track.spatial_preset or line.spatial_preset, track_chain)
            sig = state.audio_engine.painter.apply_spatial_preset(raw, preset, target_track.pan, target_track.gain_db)
            state.audio_engine._play_buffer_nonblocking(sig)
    state.telemetry.record_event({
        "category": "VOICE_TRACK_PREVIEW", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": f"Prévia solo da faixa {target_track.label} em silêncio de NVDA",
        "details": {"line_id": line.id, "track_id": target_track.id},
    })
    return {"ok": True, "spoken": "", "playing": True, "track_id": target_track.id}


@router.post("/api/lines/align-chorus")
def align_line_chorus(req: LineChorusAlignRequest) -> Dict[str, Any]:
    target_line_id = req.line_id or state.project.selected_line_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, target_line_id or "")
    spk_label = line.speaker if line else (target_line_id or "fala")
    undo_label = f"Alinhamento de coro na fala de {spk_label}"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.audio_engine.align_multi_track_chorus(
            state.project, line_id=target_line_id, technique=req.technique, direction=req.direction,
            start_word_id=req.start_word_id, end_word_id=req.end_word_id, auto_play=req.auto_play,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event({
            "category": "ANOMALY", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": f"Alinhamento de coro recusado: {res.get('spoken', '')}",
            "details": {"line_id": target_line_id, "technique": req.technique, "start_word_id": req.start_word_id, "end_word_id": req.end_word_id},
        })
        return {**res, "project": state.project.model_dump()}
    state.telemetry.record_event({
        "category": "CHORUS_ALIGNED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Alinhamento de coro aplicado."),
        "details": {"line_id": res.get("line_id"), "technique": res.get("technique"), "scope": res.get("scope"), "group_count": res.get("group_count"), "track_count": res.get("track_count"), "start_word_id": req.start_word_id, "end_word_id": req.end_word_id},
    })
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@router.get("/api/lines/{line_id}/tracks")
@router.get("/api/script/lines/{line_id}/tracks")
def get_line_tracks(line_id: str) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "tracks": []}
    return {"ok": True, "line_id": line.id, "speaker": line.speaker, "is_multi_track": line.is_multi_track, "take_mode": line.take_mode, "active_track_id": line.active_track_id, "tracks": [t.model_dump() for t in line.voice_tracks]}
