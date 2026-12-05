# Role: controller
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    ElevenLabsCastUpdateRequest,
    ElevenLabsConfigRequest,
    ElevenLabsVoiceDeleteRequest,
    ElevenLabsVoiceDesignGenerateRequest,
    ElevenLabsVoiceDesignPreviewRequest,
    ElevenLabsVoiceDesignSaveRequest,
    ElevenLabsVoiceFavoriteToggleRequest,
    ElevenLabsVoicePreviewRequest,
    ElevenLabsVoiceProfileUpdateRequest,
)

router = APIRouter()


@router.get("/api/elevenlabs/status")
def get_elevenlabs_status(
    line_id: Optional[str] = None,
    active_panel: str = "SCRIPT",
    fetch_live: bool = True,
) -> Dict[str, Any]:
    res = state.elevenlabs.get_subscription_and_cost_status(
        state.project, line_id=line_id, active_panel=active_panel, fetch_live=fetch_live
    )
    return {**res, "project": state.project.model_dump()}


@router.post("/api/elevenlabs/config")
def update_elevenlabs_config(req: ElevenLabsConfigRequest) -> Dict[str, Any]:
    undo_label = "Alteração do motor ElevenLabs"
    saved_redo = state.push_undo(undo_label)
    res: Dict[str, Any] = {"ok": True}
    try:
        if req.api_key is not None:
            res = state.elevenlabs.set_api_key(req.api_key, state.project, active_panel=req.active_panel)
            if not res.get("ok", True):
                state.rollback_last_undo(saved_redo)
                return {**res, "project": state.project.model_dump()}
        if req.quality_mode is not None or req.direction is not None:
            res = state.elevenlabs.toggle_quality_mode(
                state.project, target_mode=req.quality_mode, direction=req.direction, active_panel=req.active_panel
            )
        elif req.api_key is None:
            res = state.elevenlabs.toggle_quality_mode(state.project, active_panel=req.active_panel)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/elevenlabs/cast")
def update_elevenlabs_cast(req: ElevenLabsCastUpdateRequest) -> Dict[str, Any]:
    speaker_name = req.speaker or req.character_name or "NARRADOR"
    undo_label = f"Escalação de voz de {speaker_name}"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.cycle_speaker_voice(
            state.project, speaker=speaker_name, target_voice_id=req.voice_id,
            direction=req.direction, active_panel=req.active_panel,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.get("/api/elevenlabs/voices")
def search_elevenlabs_voices(
    q: str = "",
    gender: str = "",
    category: str = "",
    age: str = "",
    language: str = "",
    sort_by: str = "recent",
    refresh: bool = False,
    active_panel: str = "VOICE_EXPLORER",
) -> Dict[str, Any]:
    return state.elevenlabs.search_voice_catalog(
        state.project,
        query=q,
        gender=gender,
        category=category,
        age=age,
        language=language,
        sort_by=sort_by,
        force_refresh=refresh,
        active_panel=active_panel,
    )


@router.post("/api/elevenlabs/voices/favorite")
def toggle_elevenlabs_voice_favorite(req: ElevenLabsVoiceFavoriteToggleRequest) -> Dict[str, Any]:
    return state.elevenlabs.toggle_voice_favorite(
        project=state.project,
        voice_id=req.voice_id,
        voice_name=req.voice_name or "",
        public_owner_id=req.public_owner_id or "",
        tab=req.tab,
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/voices/delete")
def delete_elevenlabs_voice(req: ElevenLabsVoiceDeleteRequest) -> Dict[str, Any]:
    return state.elevenlabs.delete_voice_from_account(
        project=state.project,
        voice_id=req.voice_id,
        voice_name=req.voice_name or "",
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/voices/preview")
def preview_elevenlabs_voice(req: ElevenLabsVoicePreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_voice_sample_zero_cost(
        state.project,
        voice_id=req.voice_id,
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/voice-design/generate")
def generate_voice_design_previews(req: ElevenLabsVoiceDesignGenerateRequest) -> Dict[str, Any]:
    return state.elevenlabs.generate_voice_design_previews(
        project=state.project,
        prompt=req.prompt,
        preview_text=req.preview_text,
        gender=req.gender,
        age=req.age,
        accent=req.accent,
        accent_strength=req.accent_strength,
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/voice-design/preview")
def preview_voice_design(req: ElevenLabsVoiceDesignPreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_voice_design_sample(
        project=state.project,
        generated_voice_id=req.generated_voice_id,
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/voice-design/save")
def save_voice_design(req: ElevenLabsVoiceDesignSaveRequest) -> Dict[str, Any]:
    undo_label = f"Criação da voz '{req.voice_name}' via Voice Design"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.create_designed_voice(
            project=state.project, generated_voice_id=req.generated_voice_id, voice_name=req.voice_name,
            voice_description=req.voice_description or "", target_speaker=req.target_speaker, active_panel=req.active_panel,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    res["project"] = state.project.model_dump()
    return res


@router.post("/api/elevenlabs/voice-profile")
def update_voice_profile(req: ElevenLabsVoiceProfileUpdateRequest) -> Dict[str, Any]:
    speaker_name = (req.speaker or "NARRADOR").strip().upper()
    undo_label = f"Atualização do perfil de voz de {speaker_name}"
    saved_redo = state.push_undo(undo_label)
    effective_profile = req.voice_profile if req.voice_profile is not None else req.profile
    try:
        res = state.elevenlabs.update_speaker_voice_profile(
            project=state.project, speaker=speaker_name, profile=effective_profile, active_panel=req.active_panel,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    res["project"] = state.project.model_dump()
    return res
