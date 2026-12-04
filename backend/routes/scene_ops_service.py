# Role: service
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import AnchoredEvent, ProjectModel, Scene
from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import SceneMergeRequest, SceneSplitRequest
from backend.services.script_timeline_policy import shift_line_timing as _shift_line_timing


def recalculate_all_scene_timings(project: ProjectModel) -> None:
    """Recalcula sequencialmente os timestamps das falas e palavras após reordenar/dividir/excluir cenas."""
    cursor_t = 0
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                dur = max(200, ln.end_ms - ln.start_ms)
                gap = int(ln.custom_gap_ms) if (getattr(ln, "timing_explicitly_set", False) and ln.custom_gap_ms is not None) else (0 if cursor_t == 0 else 280)
                new_start = max(0, cursor_t + gap)
                delta = new_start - ln.start_ms
                if delta != 0:
                    _shift_line_timing(ln, delta)
                ln.end_ms = ln.start_ms + dur
                cursor_t = ln.end_ms
    state.audio_engine._sync_line_durations_and_prevent_overlap(project)
    state.audio_engine.invalidate_mix_cache()


def find_act_for_scene(project: ProjectModel, scene_id: Optional[str]) -> Tuple[Any, int]:
    for act in project.acts:
        for i, sc in enumerate(act.scenes):
            if sc.id == scene_id:
                return act, i
    return (project.acts[0], -1) if project.acts else (None, -1)


def split_scene_impl(req: SceneSplitRequest) -> Dict[str, Any]:
    target_line_id = req.line_id or state.project.selected_line_id
    if not state.project.acts:
        return {"ok": False, "spoken": "Nenhum ato disponível."}
    act = None
    target_sc_idx = -1
    target_ln_idx = -1
    for a in state.project.acts:
        for s_idx, sc in enumerate(a.scenes):
            for l_idx, ln in enumerate(sc.lines):
                if ln.id == target_line_id:
                    act, target_sc_idx, target_ln_idx = a, s_idx, l_idx
                    break
            if target_sc_idx >= 0:
                break
        if target_sc_idx >= 0:
            break

    if target_sc_idx < 0 or act is None:
        return {"ok": False, "spoken": "Fala atual não encontrada para dividir a cena."}
    src_scene = act.scenes[target_sc_idx]
    if target_ln_idx <= 0:
        return {
            "ok": False,
            "spoken": "Posicione o cursor a partir da segunda fala da cena para dividi-la em duas.",
        }

    state.push_undo(f"Divisão da cena '{src_scene.title}'")
    lines_stay = src_scene.lines[:target_ln_idx]
    lines_move = src_scene.lines[target_ln_idx:]
    stay_line_ids = {ln.id for ln in lines_stay}
    moved_line_ids = {ln.id for ln in lines_move}
    stay_word_ids = {
        w.id
        for ln in lines_stay
        for coll in ([ln.words] + [getattr(t, "words", []) or [] for t in (getattr(ln, "voice_tracks", []) or [])] + [getattr(t, "unaligned_words", []) or [] for t in (getattr(ln, "voice_tracks", []) or [])])
        for w in coll
    }
    moved_word_ids = {
        w.id
        for ln in lines_move
        for coll in ([ln.words] + [getattr(t, "words", []) or [] for t in (getattr(ln, "voice_tracks", []) or [])] + [getattr(t, "unaligned_words", []) or [] for t in (getattr(ln, "voice_tracks", []) or [])])
        for w in coll
    }
    split_start_ms = lines_move[0].start_ms if lines_move else 0
    src_scene_start_ms = src_scene.lines[0].start_ms if src_scene.lines else 0

    new_sc_id = f"scene-{uuid.uuid4().hex[:6]}"
    new_title = (req.new_scene_title or f"{src_scene.title} (Parte 2)").strip()
    events_stay: List[AnchoredEvent] = []
    events_move: List[AnchoredEvent] = []
    for ev in src_scene.scene_events:
        if ev.anchor_word_id and (ev.anchor_word_id in moved_word_ids or ev.anchor_word_id in moved_line_ids):
            ev.scene_id = new_sc_id
            events_move.append(ev)
        elif not ev.anchor_word_id and (src_scene_start_ms + ev.offset_ms) >= split_start_ms:
            ev.offset_ms = max(0, (src_scene_start_ms + ev.offset_ms) - split_start_ms)
            ev.scene_id = new_sc_id
            events_move.append(ev)
        else:
            if (
                getattr(ev, "end_anchor_word_id", None) in moved_word_ids
                or getattr(ev, "end_anchor_word_id", None) in moved_line_ids
                or getattr(ev, "end_line_id", None) in moved_line_ids
            ):
                ev.end_anchor_word_id = None
                ev.end_line_id = None
            if getattr(ev, "automation_keyframes", None):
                ev.automation_keyframes = [
                    kf for kf in ev.automation_keyframes
                    if kf.anchor_word_id not in moved_word_ids
                    and kf.anchor_word_id not in moved_line_ids
                    and getattr(kf, "anchor_line_id", None) not in moved_line_ids
                ]
            events_stay.append(ev)
    for ev in events_move:
        if getattr(ev, "end_anchor_word_id", None) in stay_word_ids or getattr(ev, "end_anchor_word_id", None) in stay_line_ids or getattr(ev, "end_line_id", None) in stay_line_ids:
            ev.end_anchor_word_id = None
            ev.end_line_id = None
        if getattr(ev, "automation_keyframes", None):
            ev.automation_keyframes = [
                kf for kf in ev.automation_keyframes
                if kf.anchor_word_id not in stay_word_ids
                and kf.anchor_word_id not in stay_line_ids
                and getattr(kf, "anchor_line_id", None) not in stay_line_ids
            ]

    src_scene.lines = lines_stay
    src_scene.scene_events = events_stay
    new_scene = Scene(
        id=new_sc_id,
        title=new_title,
        environment_preset=src_scene.environment_preset,
        reverb_wet_pct=src_scene.reverb_wet_pct,
        custom_ir_path=src_scene.custom_ir_path,
        crossfade_ms=src_scene.crossfade_ms,
        intro_preroll_ms=src_scene.intro_preroll_ms,
        outro_postroll_ms=src_scene.outro_postroll_ms,
        spillover_tail_ms=src_scene.spillover_tail_ms,
        music_bridge=src_scene.music_bridge,
        lines=lines_move,
        scene_events=events_move,
    )
    act.scenes.insert(target_sc_idx + 1, new_scene)
    recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = new_scene.id
    state.project.selected_line_id = new_scene.lines[0].id
    state.project.selected_word_id = new_scene.lines[0].words[0].id if new_scene.lines[0].words else None
    state.project.cursor_ms = new_scene.lines[0].start_ms

    spoken = (
        f"Cena dividida! Nova cena '{new_scene.title}' criada com {len(lines_move)} fala(s) "
        f"e {len(events_move)} efeito(s) ancorado(s)."
    )
    state.telemetry.record_event(
        {
            "category": "SCENE_SPLIT",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "source_scene_id": src_scene.id,
                "new_scene_id": new_scene.id,
                "new_title": new_scene.title,
                "moved_lines": len(lines_move),
                "moved_events": len(events_move),
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "new_scene_id": new_scene.id,
        "new_scene": new_scene.model_dump(),
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


def merge_scenes_impl(req: SceneMergeRequest) -> Dict[str, Any]:
    src_id = req.scene_id or state.project.selected_scene_id or (state.project.acts[0].scenes[0].id if state.project.acts and state.project.acts[0].scenes else None)
    act, idx = find_act_for_scene(state.project, src_id)
    if act is None or len(act.scenes) < 2:
        return {"ok": False, "spoken": "O projeto precisa ter pelo menos 2 cenas para fundir."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    if req.target_scene_id:
        tgt_idx = next((i for i, sc in enumerate(act.scenes) if sc.id == req.target_scene_id), -1)
    else:
        tgt_idx = idx + 1 if idx + 1 < len(act.scenes) else idx - 1

    if tgt_idx < 0 or tgt_idx >= len(act.scenes) or tgt_idx == idx:
        return {"ok": False, "spoken": "Não há cena adjacente para fundir."}

    first_idx, second_idx = (idx, tgt_idx) if idx < tgt_idx else (tgt_idx, idx)
    sc_a = act.scenes[first_idx]
    sc_b = act.scenes[second_idx]

    state.push_undo(f"Fusão das cenas '{sc_a.title}' e '{sc_b.title}'")
    sc_a_start = sc_a.lines[0].start_ms if sc_a.lines else 0
    sc_b_start = sc_b.lines[0].start_ms if sc_b.lines else (sc_a.lines[-1].end_ms if sc_a.lines else sc_a_start)
    for ev in sc_b.scene_events:
        ev.scene_id = sc_a.id
        if ev.anchor_word_id is None:
            if sc_b.lines and sc_b.lines[0].words:
                ev.anchor_word_id = sc_b.lines[0].words[0].id
            else:
                ev.offset_ms = max(0, (sc_b_start - sc_a_start) + int(ev.offset_ms or 0))
        sc_a.scene_events.append(ev)
    sc_a.lines.extend(sc_b.lines)
    act.scenes.pop(second_idx)
    recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = sc_a.id
    spoken = f"Cena '{sc_b.title}' fundida em '{sc_a.title}' ({len(sc_a.lines)} falas no total)."
    state.telemetry.record_event(
        {
            "category": "SCENE_MERGED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"kept_scene_id": sc_a.id, "merged_scene_id": sc_b.id, "total_lines": len(sc_a.lines)},
        }
    )
    state.auto_save()
    return {"ok": True, "scene_id": sc_a.id, "spoken": spoken, "project": state.project.model_dump()}
