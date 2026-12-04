# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from backend.engine.audio_engine import AudioEngine
from backend.models.project import DialogueLine, PluginInstance, ProjectModel
from backend.routes import live_state as state
from backend.services.script_timeline_policy import (
    clear_dangling_event_refs as _clear_dangling_event_refs,
    compute_safe_ripple_reclaim_ms as _compute_safe_ripple_reclaim_ms,
    relocate_or_prune_events_for_deleted_line as _relocate_or_prune_events_for_deleted_line,
    shift_line_timing as _shift_line_timing,
)
from backend.services.speaker_detection import normalize_speaker_key


def apply_cast_acoustic_inheritance(new_lines: List[DialogueLine]) -> None:
    """Herança acústica do elenco (voice_cast) para falas recém-criadas (colar/inserir)."""
    for ln in new_lines:
        spk = ln.last_generated_speaker or (ln.speakers[0] if ln.speakers else ln.speaker)
        spk_norm = spk.strip().upper() if spk else ""
        cast = state.project.voice_cast.get(spk_norm)
        if not cast and spk_norm:
            found_k = next((k for k in state.project.voice_cast if k.upper() == spk_norm), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            if not ln.spatial_explicitly_set:
                ln.spatial_preset = cast.spatial_preset
                ln.pan = cast.pan
                ln.gain_db = cast.gain_db
            if not ln.fx_explicitly_set:
                ln.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]
            for trk in ln.voice_tracks:
                if not trk.spatial_explicitly_set:
                    trk.spatial_preset = (
                        cast.spatial_preset.value
                        if hasattr(cast.spatial_preset, "value")
                        else str(cast.spatial_preset)
                    )
                    trk.pan = cast.pan
                    trk.gain_db = cast.gain_db
                if not trk.fx_explicitly_set:
                    trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]


def compute_new_speakers(detected: List[str], known_before: Any) -> List[str]:
    known_norm = {normalize_speaker_key(k) for k in known_before}
    out: List[str] = []
    for spk in detected:
        up = spk.strip().upper()
        if up and normalize_speaker_key(up) not in known_norm and up not in out:
            out.append(up)
    return out


def strip_audio_tags_str(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", text or "")).strip()


def delete_lines_from_project(
    project: ProjectModel,
    target_line_ids: List[str],
    audio_engine: Optional[AudioEngine] = None,
) -> Dict[str, Any]:
    """Apaga 1 ou mais falas do projeto aplicando Ripple no tempo e removendo SFX órfãos."""
    flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
    req_set = {lid for lid in target_line_ids if lid}
    matching = [(sc, ln) for sc, ln in flat if ln.id in req_set]
    if not matching:
        return {"ok": False, "spoken": "Fala não encontrada para apagar."}

    deleted_ids = [ln.id for _, ln in matching]
    deleted_speakers = [ln.speaker for _, ln in matching]
    first_deleted_sc, first_deleted_ln = matching[0]
    first_deleted_idx_in_scene = next(
        (i for i, ln in enumerate(first_deleted_sc.lines) if ln.id == first_deleted_ln.id), 0
    )
    first_deleted_global_idx = next(
        (i for i, (_, ln) in enumerate(flat) if ln.id == first_deleted_ln.id), 0
    )

    total_ripple_ms = 0
    for del_id in deleted_ids:
        cur_flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
        idx = next((k for k, (_, ln) in enumerate(cur_flat) if ln.id == del_id), -1)
        if idx < 0:
            continue
        del_sc, del_ln = cur_flat[idx]
        prev_ln = cur_flat[idx - 1][1] if idx > 0 else None
        del_word_ids = {w.id for w in del_ln.words}
        for trk in del_ln.voice_tracks:
            del_word_ids.update(w.id for w in trk.words)

        reclaim_pushed_ms = _relocate_or_prune_events_for_deleted_line(del_sc, del_id, del_word_ids)

        if reclaim_pushed_ms > 0:
            actual_reclaim = _compute_safe_ripple_reclaim_ms(project, del_ln.id, reclaim_pushed_ms)
            if actual_reclaim > 0:
                for _, sub_ln in cur_flat[idx:]:
                    _shift_line_timing(sub_ln, -actual_reclaim)
                total_ripple_ms += actual_reclaim

        if idx + 1 < len(cur_flat):
            nxt_ln = cur_flat[idx + 1][1]
            delta = nxt_ln.start_ms - del_ln.start_ms
            if delta <= 0:
                delta = max(0, del_ln.end_ms - del_ln.start_ms) + 300
            min_nxt_start = max(0, int(prev_ln.end_ms)) if prev_ln is not None else 0
            if nxt_ln.start_ms >= min_nxt_start and nxt_ln.start_ms - delta < min_nxt_start:
                delta = max(0, nxt_ln.start_ms - min_nxt_start)
            if delta > 0:
                for _, sub_ln in cur_flat[idx + 1 :]:
                    _shift_line_timing(sub_ln, -delta)
                total_ripple_ms += delta

        _clear_dangling_event_refs(project, del_word_ids, {del_id})
        del_sc.lines = [ln for ln in del_sc.lines if ln.id != del_id]

    remaining_flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
    if not remaining_flat:
        placeholder = DialogueLine(
            id="line-1",
            speaker=first_deleted_ln.speaker or "NARRADOR",
            text="",
            start_ms=0,
            end_ms=1000,
            words=[],
        )
        first_deleted_sc.lines.append(placeholder)
        remaining_flat = [(first_deleted_sc, placeholder)]

    if first_deleted_sc.lines:
        next_idx_in_sc = min(first_deleted_idx_in_scene, len(first_deleted_sc.lines) - 1)
        next_sc = first_deleted_sc
        next_ln = first_deleted_sc.lines[next_idx_in_sc]
    else:
        next_global_idx = min(first_deleted_global_idx, len(remaining_flat) - 1)
        next_sc, next_ln = remaining_flat[next_global_idx]
        next_idx_in_sc = next((i for i, ln in enumerate(next_sc.lines) if ln.id == next_ln.id), 0)

    project.selected_scene_id = next_sc.id
    project.selected_line_id = next_ln.id
    project.selected_word_id = next_ln.words[0].id if next_ln.words else None
    project.cursor_ms = next_ln.words[0].start_ms if next_ln.words else next_ln.start_ms
    project.selection_start_ms = None
    project.selection_end_ms = None

    if audio_engine is not None:
        audio_engine.invalidate_mix_cache()

    next_text = strip_audio_tags_str(next_ln.text) or "fala vazia"
    next_summary = f"{next_ln.speaker}: {next_text} ({next_idx_in_sc + 1} de {len(next_sc.lines)})."
    if len(deleted_ids) == 1:
        spoken = f"Fala de {deleted_speakers[0]} apagada. {next_summary}"
    else:
        spoken = f"{len(deleted_ids)} falas apagadas. {next_summary}"

    return {
        "ok": True,
        "deleted_line_ids": deleted_ids,
        "deleted_count": len(deleted_ids),
        "next_line_id": next_ln.id,
        "next_scene_id": next_sc.id,
        "ripple_shift_ms": total_ripple_ms,
        "spoken": spoken,
    }
