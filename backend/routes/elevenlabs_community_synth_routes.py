# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    ElevenLabsAppendLayerRequest,
    ElevenLabsCommunityAddRequest,
    ElevenLabsCommunityPreviewRequest,
    ElevenLabsGenerateLineRequest,
    ElevenLabsRegenerateSegmentRequest,
)

router = APIRouter()


@router.get("/api/elevenlabs/community/voices")
def get_community_voices(
    search: str = "",
    page: int = 0,
    page_size: int = 30,
    gender: str = "",
    age: str = "",
    accent: str = "",
    language: str = "",
    category: str = "",
    sort_by: str = "recent",
    active_panel: str = "COMMUNITY_VOICES",
) -> Dict[str, Any]:
    return state.elevenlabs.search_community_voices(
        project=state.project,
        search=search,
        page=page,
        page_size=page_size,
        gender=gender,
        age=age,
        accent=accent,
        language=language,
        category=category,
        sort_by=sort_by,
        active_panel=active_panel,
    )


@router.post("/api/elevenlabs/community/preview")
def preview_community_voice(req: ElevenLabsCommunityPreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_community_voice(
        project=state.project,
        voice_id=req.voice_id,
        preview_url=req.preview_url,
        voice_name=req.voice_name or "",
        active_panel=req.active_panel,
    )


@router.post("/api/elevenlabs/community/add")
def add_community_voice(req: ElevenLabsCommunityAddRequest) -> Dict[str, Any]:
    undo_label = f"Adição da voz '{req.new_name}' da comunidade"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.add_community_voice_to_account(
            project=state.project, public_owner_id=req.public_owner_id, voice_id=req.voice_id,
            new_name=req.new_name, target_speaker=req.target_speaker,
            as_layer=bool(req.as_layer), active_panel=req.active_panel,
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


@router.post("/api/elevenlabs/regenerate-segment")
def regenerate_elevenlabs_segment(req: ElevenLabsRegenerateSegmentRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo("Regeneração de trecho da fala")
    try:
        res = state.elevenlabs.regenerate_line_segment(
            state.project,
            line_id=req.line_id,
            start_word_id=req.start_word_id,
            end_word_id=req.end_word_id,
            force_new_take=req.force_new_take,
            speaker=req.speaker,
            active_panel=req.active_panel,
        )
    except Exception as exc:  # pragma: no cover - rede de segurança
        res = {"ok": False, "spoken": f"Falha ao regenerar o trecho: {type(exc).__name__}."}
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Regeneração de trecho falhou: {res.get('spoken', '')}",
                "details": {
                    "line_id": req.line_id,
                    "start_word_id": req.start_word_id,
                    "end_word_id": req.end_word_id,
                },
            }
        )
        return {**res, "project": state.project.model_dump()}
    state.auto_save()
    state.telemetry.record_event(
        {
            "category": "ELEVENLABS_SEGMENT_REGENERATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", ""),
            "details": {
                "line_id": req.line_id,
                "start_word_id": req.start_word_id,
                "end_word_id": req.end_word_id,
                "segment_text": res.get("segment_text", ""),
                "char_cost": res.get("char_cost", 0),
                "credits_charged": res.get("credits_charged", 0.0),
                "cache_hit": res.get("cache_hit", False),
                "delta_ms": res.get("delta_ms", 0),
                "take_path": res.get("take_path", ""),
                "fallback_full_line": bool(res.get("fallback_full_line", False)),
                "force_new_take": req.force_new_take,
            },
        }
    )
    return {**res, "project": state.project.model_dump()}


@router.post("/api/elevenlabs/append-layer")
def api_append_voice_layer(req: ElevenLabsAppendLayerRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    speaker_name = line.speaker if line else "Personagem"
    undo_label = f"Adição de camada de voz '{req.voice_name}' na fala de {speaker_name}"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.append_voice_layer(
            state.project, line_id=req.line_id, voice_id=req.voice_id, voice_name=req.voice_name,
            speaker=req.speaker, spatial_preset=req.spatial_preset, active_panel=req.active_panel or "VOICE_EXPLORER",
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/elevenlabs/generate-line")
def generate_elevenlabs_line(req: ElevenLabsGenerateLineRequest) -> Dict[str, Any]:
    undo_label = "Geração de novo take de voz na fala" if req.force_new_take else "Síntese de voz da fala"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.generate_dialogue_line(
            state.project, line_id=req.line_id, force_new_take=req.force_new_take,
            auto_play=req.auto_play, active_panel=req.active_panel, speaker=req.speaker,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}
