# Role: service
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import DialogueLine
from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import LineTrackGainRequest, ScriptAdjustVolumeRequest
from backend.routes.spatial_peaks_service import clear_peaks_cache
from backend.routes.volume_scope_service import (
    adjust_volume_selected_lines, adjust_volume_single_line, adjust_volume_word_clip,
    apply_gain_to_line_or_speaker, clamp_gain_db, collect_line_effective_gains,
    compute_gain_limit_flags, ensure_cast_member, is_multi_speaker_line, line_speakers_upper,
)
from backend.services.undo_coalesce_policy import build_undo_coalesce_key


def set_voice_track_gain_impl(req: LineTrackGainRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = None
    if req.track_id:
        target_track = next((t for t in line.voice_tracks if t.id == req.track_id), None)
    if not target_track and req.speaker:
        req_spk = req.speaker.strip().upper()
        target_track = next((t for t in line.voice_tracks if t.speaker and t.speaker.strip().upper() == req_spk), None)
    if not target_track and line.voice_tracks and not req.speaker:
        target_track = line.voice_tracks[0]
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}

    old_gain = float(target_track.gain_db)
    if req.gain_db is not None:
        new_gain = clamp_gain_db(req.gain_db)
    elif req.delta_db is not None:
        new_gain = clamp_gain_db(old_gain + float(req.delta_db))
    else:
        new_gain = old_gain

    changed = abs(new_gain - old_gain) > 1e-4
    target_spk = (req.speaker or target_track.speaker or line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()
    sel_set = {lid for lid in (req.line_ids or []) if lid and lid != line.id}
    eff_delta = new_gain - old_gain if req.delta_db is None else float(req.delta_db)
    secondary_lines: List[DialogueLine] = []
    secondary_will_change = False
    if sel_set:
        for act in state.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id in sel_set:
                        secondary_lines.append(ln)
                        is_ch = is_multi_speaker_line(ln)
                        vals = (
                            [float(t.gain_db) for t in ln.voice_tracks if (t.speaker or "").strip().upper() == target_spk]
                            if is_ch
                            else ([float(ln.gain_db)] + [float(t.gain_db) for t in (ln.voice_tracks or [])])
                        )
                        if any(
                            abs(clamp_gain_db(new_gain if req.gain_db is not None else (v + eff_delta)) - v) > 1e-4
                            for v in vals
                        ):
                            secondary_will_change = True

    primary_spk = (line.speakers[0] if line.speakers else line.speaker)
    primary_spk = primary_spk.strip().upper() if primary_spk else ""
    last_spk = line.last_generated_speaker.strip().upper() if line.last_generated_speaker else ""
    should_sync_line = (not is_multi_speaker_line(line)) and (
        target_track.id == line.active_track_id or len(line.voice_tracks) == 1
        or target_spk == primary_spk or (last_spk and target_spk == last_spk)
    )
    line_will_change = bool(should_sync_line and abs(new_gain - float(line.gain_db)) > 1e-4)
    existing_cast = state.project.voice_cast.get(target_spk) or next(
        (v for k, v in state.project.voice_cast.items() if k.upper() == target_spk), None
    )
    cast_will_change = bool(existing_cast is not None and abs(new_gain - float(existing_cast.gain_db)) > 1e-4)
    any_changed = changed or secondary_will_change or line_will_change or cast_will_change
    if any_changed:
        state.push_undo(f"Ajuste de volume da faixa '{target_track.label}' na fala de {line.speaker}")
        target_track.gain_db = new_gain
        target_track.spatial_explicitly_set = True
        if should_sync_line:
            line.gain_db = target_track.gain_db
            line.spatial_explicitly_set = True
        for ln in secondary_lines:
            apply_gain_to_line_or_speaker(
                ln, delta_db=eff_delta if req.gain_db is None else None,
                abs_gain_db=new_gain if req.gain_db is not None else None,
                target_speaker=target_spk if is_multi_speaker_line(ln) else None, mark_explicit=True,
            )
        ensure_cast_member(target_spk).gain_db = target_track.gain_db
    effective_gains: List[float] = [float(target_track.gain_db)]
    for ln in secondary_lines:
        is_ch = is_multi_speaker_line(ln)
        effective_gains.extend(collect_line_effective_gains(ln, target_speaker=target_spk if is_ch else None))
    hit_limit, limit_spoken = compute_gain_limit_flags(
        effective_gains,
        float(req.delta_db) if req.delta_db is not None else None,
        float(req.gain_db) if req.gain_db is not None else None,
    )
    clear_peaks_cache()
    state.audio_engine.invalidate_mix_cache()
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        state.audio_engine.refresh_active_playback_or_preview(state.project, line_id=line.id, track_id=target_track.id)

    spoken = limit_spoken or f"Volume da faixa {target_track.label} do personagem {target_spk}: {target_track.gain_db:.1f} dB."
    state.telemetry.record_event({
        "category": "VOICE_TRACK_PARAMS_UPDATED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "track_id": target_track.id, "gain_db": target_track.gain_db, "volume": target_track.volume, "speaker": target_spk, "hit_limit": hit_limit},
    })
    if any_changed:
        state.auto_save()
    return {
        "ok": True, "track_id": target_track.id, "gain_db": target_track.gain_db,
        "volume": target_track.volume, "hit_limit": hit_limit, "limit_spoken": limit_spoken,
        "spoken": spoken, "project": state.project.model_dump(),
    }


def adjust_script_volume_impl(req: ScriptAdjustVolumeRequest) -> Dict[str, Any]:
    target_line_id = req.line_id or state.project.selected_line_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, target_line_id or "")
    if line is None and state.project.acts and state.project.acts[0].scenes and state.project.acts[0].scenes[0].lines:
        line = state.project.acts[0].scenes[0].lines[0]
    if line is None and not req.speaker:
        return {"ok": False, "spoken": "Nenhuma fala encontrada para ajuste de volume.", "project": state.project.model_dump()}

    delta_db = float(req.delta_db) if req.delta_db is not None else None
    abs_gain_db = float(req.gain_db) if req.gain_db is not None else None
    if delta_db is None and abs_gain_db is None:
        delta_db = 1.0

    sel_kind = (req.selection_kind or "none").strip().lower()
    if sel_kind == "words" and line is not None and req.start_word_id and req.end_word_id and line.words:
        w_ids = [w.id for w in line.words]
        if req.start_word_id in w_ids and req.end_word_id in w_ids:
            ia, ib = sorted((w_ids.index(req.start_word_id), w_ids.index(req.end_word_id)))
            if not (ia == 0 and ib >= len(w_ids) - 1):
                return adjust_volume_word_clip(req, line, w_ids, ia, ib, delta_db, abs_gain_db)
            sel_kind = "single_line"

    if sel_kind == "lines" and req.line_ids:
        return adjust_volume_selected_lines(req, line, delta_db, abs_gain_db)

    line_spks = line_speakers_upper(line) if line is not None else []
    is_chorus_line = is_multi_speaker_line(line) if line is not None else False
    if line is not None and (sel_kind == "single_line" or (is_chorus_line and not req.speaker)):
        return adjust_volume_single_line(req, line, line_spks, is_chorus_line, delta_db, abs_gain_db)

    return _adjust_volume_character(req, line, line_spks, delta_db, abs_gain_db)


def _adjust_volume_character(
    req: ScriptAdjustVolumeRequest,
    line: Optional[DialogueLine],
    line_spks: List[str],
    delta_db: Optional[float],
    abs_gain_db: Optional[float],
) -> Dict[str, Any]:
    target_spk = (req.speaker or (line.last_generated_speaker if line else None) or (line_spks[0] if line_spks else (line.speaker if line else "NARRADOR"))).strip().upper()
    cast = ensure_cast_member(target_spk)
    is_cur_multi = is_multi_speaker_line(line) if line is not None else False
    if line is not None and (target_spk in line_spks or any((t.speaker or "").strip().upper() == target_spk for t in line.voice_tracks)):
        trk_cur = next((t for t in line.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None) if is_cur_multi else None
        old_cast_gain = float(trk_cur.gain_db if trk_cur is not None else line.gain_db) if is_cur_multi else float(line.gain_db)
    else:
        old_cast_gain = float(cast.gain_db)

    matching_lines: List[Tuple[DialogueLine, bool]] = []
    for act in state.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                spks = line_speakers_upper(ln)
                is_ln_multi = is_multi_speaker_line(ln)
                if not is_ln_multi and len(spks) == 1 and spks[0] == target_spk:
                    matching_lines.append((ln, False))
                elif is_ln_multi and (target_spk in spks or any((t.speaker or "").strip().upper() == target_spk for t in ln.voice_tracks)):
                    matching_lines.append((ln, True))

    new_cast_gain = clamp_gain_db(abs_gain_db if abs_gain_db is not None else (float(cast.gain_db) + float(delta_db or 0.0)))
    will_change_any = abs(new_cast_gain - float(cast.gain_db)) > 1e-4
    for ln, is_ch in matching_lines:
        vals = [float(t.gain_db) for t in ln.voice_tracks if (t.speaker or "").strip().upper() == target_spk] if is_ch else ([float(ln.gain_db)] + [float(t.gain_db) for t in (ln.voice_tracks or [])])
        if any(abs(clamp_gain_db(abs_gain_db if abs_gain_db is not None else (v + float(delta_db or 0.0))) - v) > 1e-4 for v in vals):
            will_change_any = True
    if will_change_any:
        state.push_undo(f"Ajuste de volume do personagem {target_spk}", coalesce_key=build_undo_coalesce_key("vol_char", target_spk, "gain"))

    modified_lines_count, modified_chorus_tracks_count = 0, 0
    observed_gains: List[float] = []
    any_mutated = will_change_any
    for ln, is_ch in matching_lines:
        _, _, line_changed = apply_gain_to_line_or_speaker(ln, delta_db=delta_db, abs_gain_db=abs_gain_db, target_speaker=target_spk if is_ch else None, mark_explicit=False)
        any_mutated = any_mutated or line_changed
        if is_ch:
            if any((t.speaker or "").strip().upper() == target_spk for t in ln.voice_tracks):
                modified_chorus_tracks_count += 1
                observed_gains.extend(collect_line_effective_gains(ln, target_speaker=target_spk))
        else:
            modified_lines_count += 1
            observed_gains.extend(collect_line_effective_gains(ln))

    cur_line_spks = line_speakers_upper(line) if line is not None else []
    if line is not None and is_multi_speaker_line(line) and (target_spk in cur_line_spks or any((t.speaker or "").strip().upper() == target_spk for t in line.voice_tracks)):
        trk_ref = next((t for t in line.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
        ref_gain = float(trk_ref.gain_db) if trk_ref is not None else (float(observed_gains[0]) if observed_gains else float(line.gain_db))
    elif line is not None and target_spk in cur_line_spks:
        ref_gain = float(line.gain_db)
    else:
        ref_gain = float(observed_gains[0]) if observed_gains else new_cast_gain
    cast.gain_db = ref_gain

    hit_limit, limit_spoken = compute_gain_limit_flags(observed_gains or [ref_gain], delta_db, abs_gain_db)
    clear_peaks_cache()
    state.audio_engine.invalidate_mix_cache()
    preview_info = {}
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        preview_info = state.audio_engine.refresh_active_playback_or_preview(
            state.project, line_id=line.id if line is not None else (matching_lines[0][0].id if matching_lines else None), word_id=req.word_id,
        )
    spoken = limit_spoken or (
        f"Volume do personagem {target_spk}: {ref_gain:+.1f} dB (aplicado em {modified_lines_count} fala(s) solo"
        + (f" e {modified_chorus_tracks_count} faixa(s) de coro)." if modified_chorus_tracks_count else ").")
    )
    state.telemetry.record_event({
        "category": "VOLUME_ADJUSTED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"scope": "CHARACTER", "speaker": target_spk, "old_gain_db": old_cast_gain, "gain_db": ref_gain, "delta_db": delta_db, "modified_solo_lines": modified_lines_count, "modified_chorus_tracks": modified_chorus_tracks_count, "hit_limit": hit_limit, "preview_mode": preview_info.get("mode")},
    })
    if any_mutated:
        state.auto_save()
    return {
        "ok": True, "scope": "CHARACTER", "speaker": target_spk, "gain_db": ref_gain,
        "modified_count": modified_lines_count + modified_chorus_tracks_count,
        "modified_solo_lines": modified_lines_count, "modified_chorus_tracks": modified_chorus_tracks_count,
        "hit_limit": hit_limit, "limit_spoken": limit_spoken, "preview": preview_info,
        "spoken": spoken, "project": state.project.model_dump(),
    }
