# Role: service
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from backend.models.project import DialogueLine, VoiceCastMember, VoiceTrack
from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import LineTrackPanRequest
from backend.routes.volume_scope_service import is_multi_speaker_line


def _should_sync_line_pan(ln: DialogueLine, trk: VoiceTrack) -> bool:
    if is_multi_speaker_line(ln):
        return False
    primary_spk = (ln.speakers[0] if ln.speakers else ln.speaker)
    primary_spk = primary_spk.strip().upper() if primary_spk else ""
    last_spk = ln.last_generated_speaker.strip().upper() if ln.last_generated_speaker else ""
    trk_spk = (trk.speaker or "").strip().upper()
    return bool(trk.id == ln.active_track_id or len(ln.voice_tracks) == 1 or trk_spk == primary_spk or (last_spk and trk_spk == last_spk))


def apply_pan_to_line_track(ln: DialogueLine, trk: VoiceTrack, new_pan: float, mark_explicit: bool = True) -> None:
    trk.pan = round(max(-1.0, min(1.0, float(new_pan))), 2)
    if mark_explicit:
        trk.spatial_explicitly_set = True
    if _should_sync_line_pan(ln, trk):
        ln.pan = trk.pan
        if mark_explicit:
            ln.spatial_explicitly_set = True


def resolve_spread_width(line: DialogueLine, spread_mode: str) -> Tuple[float, str]:
    cycle = [
        (0.45, "Palco Confortável (±45% Esq/Dir)"),
        (0.75, "Palco Amplo (±75% Esq/Dir)"),
        (-0.45, "Palco Invertido (±45% Dir/Esq)"),
        (0.0, "Centro (0%)"),
    ]
    mode_up = str(spread_mode or "CYCLE").strip().upper()
    fixed_map = {"STAGE_45": cycle[0], "STAGE_75": cycle[1], "INV_45": cycle[2], "CENTER": cycle[3]}
    if mode_up in fixed_map:
        return fixed_map[mode_up]
    enabled = [t for t in (line.voice_tracks or []) if t.enabled]
    cur_w = float(enabled[-1].pan) if len(enabled) >= 2 else 0.0
    cur_idx = next((i for i, (w, _) in enumerate(cycle) if abs(cur_w - w) <= 0.05), -1)
    step = -1 if mode_up == "CYCLE_REV" else 1
    next_idx = (len(cycle) - 1 if cur_idx < 0 else (cur_idx + step) % len(cycle)) if step < 0 else ((cur_idx + 1) % len(cycle))
    return cycle[next_idx]


def set_voice_track_pan_impl(req: LineTrackPanRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}

    should_update_cast = bool(req.update_cast) if req.update_cast is not None else (req.spread_mode is None)
    sel_ids = [lid for lid in (req.line_ids or []) if lid]
    if line.id not in sel_ids:
        sel_ids.insert(0, line.id)

    if req.spread_mode:
        width, mode_lbl = resolve_spread_width(line, req.spread_mode)
        state.push_undo(f"Espalhamento estéreo ({mode_lbl}) na fala de {line.speaker}")
        touched_lines: List[DialogueLine] = []
        for lid in sel_ids:
            _, ln_item = state.elevenlabs._find_line_and_scene(state.project, lid)
            if ln_item is None:
                continue
            enabled_trks = [t for t in ln_item.voice_tracks if t.enabled] or list(ln_item.voice_tracks)
            n_trks = len(enabled_trks)
            for idx_t, trk_item in enumerate(enabled_trks):
                if abs(width) <= 1e-4 or n_trks < 2:
                    t_pan = 0.0
                else:
                    ratio = (2.0 * idx_t / float(n_trks - 1)) - 1.0
                    t_pan = round(width * ratio, 2)
                apply_pan_to_line_track(ln_item, trk_item, t_pan, mark_explicit=True)
            touched_lines.append(ln_item)

        state.audio_engine.invalidate_mix_cache()
        if req.auto_preview or state.audio_engine.is_timeline_playing():
            state.audio_engine.refresh_active_playback_or_preview(state.project, line_id=line.id)

        primary_enabled = [t for t in line.voice_tracks if t.enabled] or list(line.voice_tracks)
        pos_parts = [
            f"{(t.speaker or t.label)} ({'Centro' if t.pan == 0 else (f'{abs(int(round(t.pan * 100)))}% Esq' if t.pan < 0 else f'{int(round(t.pan * 100))}% Dir')})"
            for t in primary_enabled
        ]
        batch_suffix = f" em {len(touched_lines)} falas" if len(touched_lines) > 1 else ""
        spoken = f"{mode_lbl} aplicado{batch_suffix}: {', '.join(pos_parts)}."
        state.telemetry.record_event(
            {
                "category": "VOICE_TRACK_PARAMS_UPDATED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": line.start_ms,
                "summary": spoken,
                "details": {"line_id": line.id, "line_ids": sel_ids, "spread_mode": req.spread_mode, "width": width},
            }
        )
        state.auto_save()
        return {
            "ok": True,
            "spread_mode": req.spread_mode,
            "width": width,
            "hit_limit": False,
            "limit_spoken": "",
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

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

    old_pan = round(float(target_track.pan or 0.0), 2)
    if req.pan is not None:
        new_pan = round(max(-1.0, min(1.0, float(req.pan))), 2)
    elif req.delta_pan is not None:
        new_pan = round(max(-1.0, min(1.0, old_pan + float(req.delta_pan))), 2)
    else:
        new_pan = old_pan

    target_spk = (req.speaker or target_track.speaker or line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()
    trk_idx_in_line = next((i for i, t in enumerate(line.voice_tracks) if t.id == target_track.id), 0)
    secondary_targets: List[Tuple[DialogueLine, VoiceTrack, float]] = []
    for lid in sel_ids:
        if lid == line.id:
            continue
        _, other_ln = state.elevenlabs._find_line_and_scene(state.project, lid)
        if other_ln is None or not other_ln.voice_tracks:
            continue
        other_trk = next((t for t in other_ln.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
        if other_trk is None and trk_idx_in_line < len(other_ln.voice_tracks):
            other_trk = other_ln.voice_tracks[trk_idx_in_line]
        if other_trk is not None:
            o_pan = new_pan if req.pan is not None else round(max(-1.0, min(1.0, float(other_trk.pan or 0.0) + float(req.delta_pan or 0.0))), 2)
            secondary_targets.append((other_ln, other_trk, o_pan))

    existing_cast = state.project.voice_cast.get(target_spk) or next(
        (v for k, v in state.project.voice_cast.items() if k.upper() == target_spk), None
    )
    primary_changed = abs(new_pan - old_pan) > 1e-4 or (_should_sync_line_pan(line, target_track) and abs(new_pan - float(line.pan or 0.0)) > 1e-4)
    secondary_changed = any(
        abs(o_pan - float(o_trk.pan or 0.0)) > 1e-4 or (_should_sync_line_pan(o_ln, o_trk) and abs(o_pan - float(o_ln.pan or 0.0)) > 1e-4)
        for o_ln, o_trk, o_pan in secondary_targets
    )
    cast_changed = bool(should_update_cast and existing_cast is not None and abs(new_pan - float(existing_cast.pan or 0.0)) > 1e-4)
    any_changed = primary_changed or secondary_changed or cast_changed

    all_new_pans = [new_pan] + [o_pan for _, _, o_pan in secondary_targets]
    hit_left = bool(all_new_pans) and all(p <= -1.0 + 1e-4 for p in all_new_pans) and (
        (req.delta_pan is not None and req.delta_pan < 0) or (req.pan is not None and float(req.pan) <= -1.0)
    )
    hit_right = bool(all_new_pans) and all(p >= 1.0 - 1e-4 for p in all_new_pans) and (
        (req.delta_pan is not None and req.delta_pan > 0) or (req.pan is not None and float(req.pan) >= 1.0)
    )
    hit_center = bool(not secondary_targets and req.delta_pan is not None and abs(new_pan) < 1e-4 and abs(old_pan) > 1e-4)
    hit_limit = bool(hit_left or hit_right or hit_center)
    limit_spoken = (
        "Limite máximo à esquerda atingido (100% Esquerda)."
        if hit_left
        else ("Limite máximo à direita atingido (100% Direita)." if hit_right else ("Centro (0%)." if hit_center else ""))
    )

    if any_changed:
        state.push_undo(f"Ajuste de pan da faixa '{target_track.label}' na fala de {line.speaker}")
        apply_pan_to_line_track(line, target_track, new_pan, mark_explicit=True)
        for other_ln, other_trk, o_pan in secondary_targets:
            apply_pan_to_line_track(other_ln, other_trk, o_pan, mark_explicit=True)
        if should_update_cast:
            cast = existing_cast
            if cast is None:
                cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                state.project.voice_cast[target_spk] = cast
            cast.pan = target_track.pan

    state.audio_engine.invalidate_mix_cache()
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        state.audio_engine.refresh_active_playback_or_preview(
            state.project, line_id=line.id, track_id=target_track.id
        )

    spoken = limit_spoken or f"Pan da faixa {target_track.label} do personagem {target_spk}: {target_track.pan:+.2f}."
    state.telemetry.record_event({
        "category": "VOICE_TRACK_PARAMS_UPDATED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": line.start_ms, "summary": spoken,
        "details": {"line_id": line.id, "track_id": target_track.id, "pan": target_track.pan, "speaker": target_spk, "hit_limit": hit_limit, "update_cast": should_update_cast},
    })
    if any_changed:
        state.auto_save()
    return {
        "ok": True, "track_id": target_track.id, "pan": target_track.pan,
        "hit_limit": hit_limit, "limit_spoken": limit_spoken, "spoken": spoken,
        "project": state.project.model_dump(),
    }
