# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_project_audio import ExportProjectRequest, TransportPlayRequest
from backend.routes.schemas_sfx import AnchorSfxRequest, SfxPreviewRequest, SfxRemoveRequest
from backend.routes.sfx_operations_service import remove_anchored_sfx_impl, resolve_sfx_candidate

router = APIRouter()


@router.get("/api/sfx/search")
def search_sfx(q: str = "", limit: int = 60) -> Dict[str, Any]:
    items = state.sfx_librarian.search(q, limit=limit)
    return {"query": q, "count": len(items), "items": items}


@router.post("/api/transport/play")
def transport_play(req: TransportPlayRequest) -> Dict[str, Any]:
    res = state.audio_engine.play_story_from_cursor(
        state.project,
        cursor_ms=req.cursor_ms,
        duration_ms=req.duration_ms,
        mode=req.mode,
        line_id=req.line_id,
        word_id=req.word_id,
        loop=req.loop,
    )
    res["loop"] = bool(req.loop)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": True,
            "summary": (
                f"Reprodução ({res.get('mode', req.mode)}) iniciada em {state.project.cursor_ms}ms "
                f"(palavra: '{res.get('word_text', '')}', duração: {res.get('played_duration_ms', 0)}ms)"
            ),
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


@router.post("/api/transport/stop")
def transport_stop() -> Dict[str, Any]:
    res = state.audio_engine.stop_playback(state.project)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": False,
            "summary": f"Reprodução pausada em {state.project.cursor_ms}ms",
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


@router.get("/api/transport/position")
def transport_position() -> Dict[str, Any]:
    """Consulta leve (polling) da posição real da reprodução na linha do tempo."""
    position_ms = state.audio_engine.get_playback_position_ms()
    is_playing = position_ms is not None
    state.telemetry.record_event(
        {
            "category": "TRANSPORT_POSITION_QUERY",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": is_playing,
            "summary": f"Posição de reprodução consultada: {position_ms if is_playing else 'parado'}",
        }
    )
    return {"is_playing": is_playing, "position_ms": position_ms}


@router.post("/api/sfx/preview")
def preview_sfx_isolated(req: SfxPreviewRequest) -> Dict[str, Any]:
    candidate, err_msg = resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    res = state.audio_engine.preview_sfx_isolated(candidate)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Preview isolado do efeito {candidate['name']}",
            "details": res,
        }
    )
    return res


@router.post("/api/sfx/audition")
def audition_sfx_in_place(req: AnchorSfxRequest) -> Dict[str, Any]:
    candidate, err_msg = resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    res = state.audio_engine.render_audition_in_place(
        state.project,
        candidate,
        req.word_id,
        offset_ms=req.offset_ms,
        layer=req.layer,
        spatial_preset=req.spatial_preset,
        gain_db=req.gain_db,
    )
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Audition in Place executado para {candidate['name']}",
            "details": res,
        }
    )
    return res


@router.post("/api/sfx/anchor")
def anchor_sfx(req: AnchorSfxRequest) -> Dict[str, Any]:
    candidate, err_msg = resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    undo_label = "Ancoragem de efeito sonoro"
    saved_redo = state.push_undo(undo_label)
    try:
        evt = state.audio_engine.anchor_sfx_to_word(
            state.project,
            candidate,
            word_id=req.word_id,
            layer=req.layer,
            spatial_preset=req.spatial_preset,
            gain_db=req.gain_db,
            offset_ms=req.offset_ms,
            entry_mode=req.entry_mode,
            loop_scene=req.loop_scene,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if req.pan is not None:
        evt.pan = round(max(-1.0, min(1.0, float(req.pan))), 2)
    _, _, word = state.audio_engine.find_word_by_id(state.project, req.word_id or state.project.selected_word_id)
    word_text = word.text if word else "início da cena"
    if evt.offset_ms < 0:
        pre_s = abs(evt.offset_ms) / 1000.0
        mode_desc = (
            f"abrindo {pre_s:.1f}s de espaço com Ripple"
            if evt.entry_mode != "OVERLAP"
            else "sobrepondo fala anterior"
        )
        spoken = f"'{evt.name}' ancorado na palavra '{word_text}' iniciando {pre_s:.1f}s antes ({mode_desc})."
    elif evt.offset_ms > 0:
        post_s = evt.offset_ms / 1000.0
        spoken = f"'{evt.name}' ancorado na palavra '{word_text}' iniciando {post_s:.1f}s depois."
    elif evt.layer.value in ("AMBIENCE", "MUSIC"):
        spoken = f"'{evt.name}' ancorado na palavra '{word_text}' em loop até o fim da cena."
    else:
        spoken = (
            f"Efeito '{candidate['name']}' ancorado na palavra '{word_text}' "
            f"(Sync Point de impacto alinhado em {candidate['sync_point_ms']} ms)."
        )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": evt.model_dump(),
        }
    )
    state.auto_save()
    return {"ok": True, "event": evt.model_dump(), "project": state.project.model_dump(), "spoken": spoken}


@router.post("/api/sfx/remove")
def remove_anchored_sfx(req: SfxRemoveRequest = SfxRemoveRequest()) -> Dict[str, Any]:
    return remove_anchored_sfx_impl(req)


@router.post("/api/export")
@router.post("/api/project/export")
def export_project_endpoint(req: ExportProjectRequest) -> Dict[str, Any]:
    res = state.export_service.export_project(
        state.project,
        audio_engine=state.audio_engine,
        scope=req.scope,
        delivery=req.delivery,
        audio_format=req.format,
        sample_rate=req.sample_rate,
        lufs_preset=req.lufs_preset,
        export_subtitles=req.export_subtitles,
        subtitles_srt=req.subtitles_srt,
        subtitles_vtt=req.subtitles_vtt,
        subtitles_txt=req.subtitles_txt,
        embed_chapters=req.embed_chapters,
        output_dir=req.output_dir,
        scene_id=req.scene_id or state.project.selected_scene_id,
    )
    files_list = res.get("files", [])
    spoken = res.get("spoken") or f"Exportação concluída com {len(files_list)} arquivo(s)."
    state.telemetry.record_event(
        {
            "category": "EXPORT_PROJECT",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scope": req.scope,
                "delivery": req.delivery,
                "format": req.format,
                "lufs_preset": req.lufs_preset,
                "files_count": len(files_list),
                "export_dir": res.get("export_dir"),
            },
        }
    )
    return {**res, "spoken": spoken, "project": state.project.model_dump()}
