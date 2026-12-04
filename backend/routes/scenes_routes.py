# Role: controller
from __future__ import annotations

import math
import uuid
from typing import Any, Dict

from fastapi import APIRouter

from backend.models.project import Scene
from backend.routes import live_state as state
from backend.routes.scene_ops_service import (
    find_act_for_scene,
    merge_scenes_impl,
    recalculate_all_scene_timings,
    split_scene_impl,
)
from backend.routes.schemas_script_tracks import (
    SceneCreateRequest,
    SceneDeleteRequest,
    SceneMergeRequest,
    SceneReorderRequest,
    SceneSplitRequest,
    SceneUpdateRequest,
)
from backend.routes.script_lines_service import apply_cast_acoustic_inheritance
from backend.services.script_timeline_policy import (
    clear_dangling_event_refs as _clear_dangling_event_refs,
)
from backend.services.speaker_detection import collect_known_speakers

router = APIRouter()


@router.post("/api/scenes/create")
def api_create_scene(req: SceneCreateRequest) -> Dict[str, Any]:
    if not state.project.acts:
        return {"ok": False, "spoken": "Nenhum ato encontrado no projeto."}
    anchor_id = req.anchor_scene_id or state.project.selected_scene_id
    act, anchor_idx = find_act_for_scene(state.project, anchor_id)
    if anchor_idx < 0:
        anchor_idx = max(0, len(act.scenes) - 1)
    pos = "before" if str(req.position or "after").strip().lower() == "before" else "after"
    insert_idx = max(0, anchor_idx if pos == "before" else anchor_idx + 1)

    state.push_undo(f"Criação da cena '{req.title}'")
    new_sc_id = f"scene-{uuid.uuid4().hex[:6]}"
    spk = (req.initial_speaker or "NARRADOR").strip().upper()
    txt = (req.initial_text or "Nova cena iniciada.").strip()
    new_lines = state.whisper.parse_raw_script_into_lines(
        f"{spk}: {txt}",
        start_offset_ms=0,
        known_speakers=collect_known_speakers(state.project),
        default_speaker=spk,
    )
    apply_cast_acoustic_inheritance(new_lines)

    new_scene = Scene(
        id=new_sc_id,
        title=(req.title or f"Cena {len(act.scenes) + 1}").strip(),
        environment_preset=req.environment_preset,
        crossfade_ms=max(0, int(req.crossfade_ms)),
        lines=new_lines,
        scene_events=[],
    )
    act.scenes.insert(insert_idx, new_scene)
    recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = new_scene.id
    if new_scene.lines:
        state.project.selected_line_id = new_scene.lines[0].id
        state.project.selected_word_id = new_scene.lines[0].words[0].id if new_scene.lines[0].words else None
        state.project.cursor_ms = new_scene.lines[0].start_ms

    spoken = f"Cena '{new_scene.title}' criada ({insert_idx + 1} de {len(act.scenes)})."
    state.telemetry.record_event(
        {
            "category": "SCENE_CREATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"scene_id": new_scene.id, "title": new_scene.title, "index": insert_idx},
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "scene": new_scene.model_dump(),
        "scene_id": new_scene.id,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@router.post("/api/scenes/update")
def api_update_scene(req: SceneUpdateRequest) -> Dict[str, Any]:
    target_sc = None
    for act in state.project.acts:
        for sc in act.scenes:
            if sc.id == req.scene_id:
                target_sc = sc
                break
        if target_sc:
            break
    if not target_sc:
        return {"ok": False, "spoken": "Cena não encontrada."}

    state.push_undo(f"Edição das propriedades da cena '{target_sc.title}'")
    if req.title is not None and req.title.strip():
        target_sc.title = req.title.strip()
    if req.environment_preset is not None:
        target_sc.environment_preset = req.environment_preset
    if req.crossfade_ms is not None:
        target_sc.crossfade_ms = max(0, min(60000, int(req.crossfade_ms)))
    if req.reverb_wet_pct is not None:
        wet_val = float(req.reverb_wet_pct)
        if math.isfinite(wet_val):
            target_sc.reverb_wet_pct = max(0.0, min(100.0, wet_val))
    if req.spillover_tail_ms is not None:
        target_sc.spillover_tail_ms = max(0, min(5000, int(req.spillover_tail_ms)))
    if req.intro_preroll_ms is not None:
        target_sc.intro_preroll_ms = max(0, min(30000, int(req.intro_preroll_ms)))
    if req.outro_postroll_ms is not None:
        target_sc.outro_postroll_ms = max(0, min(30000, int(req.outro_postroll_ms)))
    if "custom_ir_path" in req.model_fields_set:
        target_sc.custom_ir_path = (req.custom_ir_path or "").strip() or None
    if req.music_bridge is not None:
        target_sc.music_bridge = bool(req.music_bridge)

    state.audio_engine.invalidate_mix_cache()
    env_str = getattr(target_sc.environment_preset, "value", str(target_sc.environment_preset))
    spoken = f"Cena '{target_sc.title}' atualizada (Ambiente: {env_str}, Crossfade: {target_sc.crossfade_ms}ms)."
    state.telemetry.record_event(
        {
            "category": "SCENE_UPDATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"scene_id": target_sc.id, "title": target_sc.title, "environment_preset": env_str, "crossfade_ms": target_sc.crossfade_ms},
        }
    )
    state.auto_save()
    return {"ok": True, "scene": target_sc.model_dump(), "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/scenes/split")
def api_split_scene(req: SceneSplitRequest) -> Dict[str, Any]:
    return split_scene_impl(req)


@router.post("/api/scenes/merge")
def api_merge_scenes(req: SceneMergeRequest) -> Dict[str, Any]:
    return merge_scenes_impl(req)


@router.post("/api/scenes/reorder")
def api_reorder_scene(req: SceneReorderRequest) -> Dict[str, Any]:
    act, idx = find_act_for_scene(state.project, req.scene_id)
    if act is None or len(act.scenes) < 2:
        return {"ok": False, "spoken": "O projeto precisa ter pelo menos 2 cenas para reordenar."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    step = -1 if int(req.direction) < 0 else 1
    new_idx = idx + step
    if new_idx < 0:
        return {"ok": False, "spoken": f"'{act.scenes[idx].title}' já é a primeira cena (1 de {len(act.scenes)})."}
    if new_idx >= len(act.scenes):
        return {"ok": False, "spoken": f"'{act.scenes[idx].title}' já é a última cena ({len(act.scenes)} de {len(act.scenes)})."}

    sc_title = act.scenes[idx].title
    state.push_undo(f"Reordenação da cena '{sc_title}'")
    act.scenes[idx], act.scenes[new_idx] = act.scenes[new_idx], act.scenes[idx]
    recalculate_all_scene_timings(state.project)

    dir_str = "subiu" if step < 0 else "desceu"
    spoken = f"Cena '{sc_title}' {dir_str} para a posição {new_idx + 1} de {len(act.scenes)}."
    state.telemetry.record_event(
        {
            "category": "SCENE_REORDERED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"scene_id": req.scene_id, "old_index": idx, "new_index": new_idx},
        }
    )
    state.auto_save()
    return {"ok": True, "scene_id": req.scene_id, "new_index": new_idx, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/api/scenes/delete")
def api_delete_scene(req: SceneDeleteRequest) -> Dict[str, Any]:
    act, idx = find_act_for_scene(state.project, req.scene_id)
    if act is None or len(act.scenes) <= 1:
        return {"ok": False, "spoken": "Não é possível excluir a única cena do projeto."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    del_sc = act.scenes[idx]
    del_line_ids = {ln.id for ln in del_sc.lines}
    del_word_ids = {w.id for ln in del_sc.lines for w in ln.words}
    for ln in del_sc.lines:
        for trk in ln.voice_tracks:
            del_word_ids.update(w.id for w in trk.words)
    state.push_undo(f"Exclusão da cena '{del_sc.title}'")
    act.scenes.pop(idx)
    _clear_dangling_event_refs(state.project, del_word_ids, del_line_ids)
    recalculate_all_scene_timings(state.project)

    next_sc = act.scenes[min(idx, len(act.scenes) - 1)]
    state.project.selected_scene_id = next_sc.id
    if next_sc.lines:
        state.project.selected_line_id = next_sc.lines[0].id
        state.project.selected_word_id = next_sc.lines[0].words[0].id if next_sc.lines[0].words else None
        state.project.cursor_ms = next_sc.lines[0].start_ms

    spoken = f"Cena '{del_sc.title}' excluída. Foco movido para '{next_sc.title}'."
    state.telemetry.record_event(
        {
            "category": "SCENE_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"deleted_scene_id": del_sc.id, "deleted_title": del_sc.title, "next_scene_id": next_sc.id},
        }
    )
    state.auto_save()
    return {"ok": True, "deleted_scene_id": del_sc.id, "next_scene_id": next_sc.id, "spoken": spoken, "project": state.project.model_dump()}
