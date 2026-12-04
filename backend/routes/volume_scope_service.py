# Role: service
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import DialogueLine, VoiceCastMember
from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import ScriptAdjustVolumeRequest
from backend.routes.spatial_peaks_service import clear_peaks_cache
from backend.services.speaker_detection import split_speaker_names
from backend.services.undo_coalesce_policy import build_undo_coalesce_key

MIN_GAIN_DB = -60.0
MAX_GAIN_DB = 24.0


def clamp_gain_db(val: float) -> float:
    return round(max(MIN_GAIN_DB, min(MAX_GAIN_DB, float(val))), 2)


def ensure_cast_member(speaker_upper: str) -> VoiceCastMember:
    cast = state.project.voice_cast.get(speaker_upper) or next(
        (v for k, v in state.project.voice_cast.items() if k.upper() == speaker_upper), None
    )
    if not cast:
        cast = VoiceCastMember(speaker=speaker_upper, voice_id="eleven-voice-1", voice_name="Adam")
        state.project.voice_cast[speaker_upper] = cast
    return cast


def line_speakers_upper(ln: DialogueLine) -> List[str]:
    if getattr(ln, "speakers", None):
        return [s.strip().upper() for s in ln.speakers if s and s.strip()]
    raw = (ln.speaker or "").strip()
    if not raw:
        return ["NARRADOR"]
    parts = [p.strip().upper() for p in split_speaker_names(raw) if p.strip()]
    return parts or [raw.upper()]


def is_multi_speaker_line(ln: DialogueLine) -> bool:
    if len(line_speakers_upper(ln)) > 1:
        return True
    track_spks = {(t.speaker or "").strip().upper() for t in (ln.voice_tracks or []) if (t.speaker or "").strip()}
    return len(track_spks) > 1


def apply_gain_to_line_or_speaker(
    ln: DialogueLine, delta_db: Optional[float] = None, abs_gain_db: Optional[float] = None,
    target_speaker: Optional[str] = None, mark_explicit: bool = False,
) -> Tuple[float, float, bool]:
    tgt_spk = target_speaker.strip().upper() if target_speaker else None
    if is_multi_speaker_line(ln) and tgt_spk:
        matched_tracks = [t for t in ln.voice_tracks if (t.speaker or "").strip().upper() == tgt_spk]
        if not matched_tracks:
            return float(ln.gain_db), float(ln.gain_db), False
        old_g = float(matched_tracks[0].gain_db)
        changed_any, new_g = False, old_g
        for t in matched_tracks:
            t_old = float(t.gain_db)
            t_new = clamp_gain_db(abs_gain_db if abs_gain_db is not None else (t_old + float(delta_db or 0.0)))
            changed_any = changed_any or abs(t_new - t_old) > 1e-4
            t.gain_db = t_new
            t.spatial_explicitly_set = True
            new_g = t_new
        ln.last_generated_speaker = tgt_spk
        return old_g, new_g, changed_any

    orig_line_gain = float(ln.gain_db)
    active_trk = (ln.get_active_track() or ln.voice_tracks[0]) if ln.voice_tracks else None
    old_g = float(active_trk.gain_db) if active_trk is not None else orig_line_gain
    new_g = clamp_gain_db(abs_gain_db if abs_gain_db is not None else (old_g + float(delta_db or 0.0)))
    changed = abs(new_g - old_g) > 1e-4 or abs(new_g - orig_line_gain) > 1e-4
    ln.gain_db = new_g
    if mark_explicit:
        ln.spatial_explicitly_set = True
    for t in ln.voice_tracks:
        t_old = float(t.gain_db)
        t_new = clamp_gain_db(abs_gain_db if abs_gain_db is not None else (t_old + float(delta_db or 0.0)))
        changed = changed or abs(t_new - t_old) > 1e-4
        t.gain_db = t_new
        if mark_explicit:
            t.spatial_explicitly_set = True
    return old_g, new_g, changed


def collect_line_effective_gains(ln: DialogueLine, target_speaker: Optional[str] = None) -> List[float]:
    tgt_spk = target_speaker.strip().upper() if target_speaker else None
    if is_multi_speaker_line(ln) and tgt_spk:
        matched = [float(t.gain_db) for t in ln.voice_tracks if (t.speaker or "").strip().upper() == tgt_spk]
        return matched
    if ln.voice_tracks:
        return [float(t.gain_db) for t in ln.voice_tracks]
    return [float(ln.gain_db)]


def compute_gain_limit_flags(
    gains: List[float], delta_db: Optional[float], abs_gain_db: Optional[float]
) -> Tuple[bool, str]:
    hit_max = bool(gains) and all(g >= MAX_GAIN_DB - 1e-4 for g in gains) and (
        (delta_db is not None and delta_db > 0) or (abs_gain_db is not None and abs_gain_db >= MAX_GAIN_DB)
    )
    hit_min = bool(gains) and all(g <= MIN_GAIN_DB + 1e-4 for g in gains) and (
        (delta_db is not None and delta_db < 0) or (abs_gain_db is not None and abs_gain_db <= MIN_GAIN_DB)
    )
    limit_spoken = (
        f"Limite máximo de volume atingido (+{MAX_GAIN_DB:.1f} dB)."
        if hit_max
        else (f"Limite mínimo de volume atingido ({MIN_GAIN_DB:.1f} dB)." if hit_min else "")
    )
    return bool(hit_max or hit_min), limit_spoken


def adjust_volume_word_clip(
    req: ScriptAdjustVolumeRequest, line: DialogueLine, w_ids: List[str], ia: int, ib: int, delta_db: Optional[float], abs_gain_db: Optional[float],
) -> Dict[str, Any]:
    eff_delta = delta_db if delta_db is not None else (float(abs_gain_db or 0.0) - float(line.gain_db))
    before_snap = state.project.model_dump()
    clip_res = state.audio_engine.apply_word_selection_clip_gain(
        state.project, line_id=line.id, start_word_id=w_ids[ia], end_word_id=w_ids[ib], delta_db=eff_delta,
    )
    if not bool(clip_res.get("ok")):
        return {**clip_res, "hit_limit": False, "limit_spoken": "", "preview": {}, "project": state.project.model_dump()}
    state.push_undo(f"Clip Gain ({eff_delta:+.1f} dB) em palavras da fala de {line.speaker}", snapshot_override=before_snap)
    clear_peaks_cache()
    preview_info = {}
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        preview_info = state.audio_engine.refresh_active_playback_or_preview(
            state.project, line_id=line.id, start_word_id=w_ids[ia], end_word_id=w_ids[ib],
        )
    state.telemetry.record_event({
        "category": "VOLUME_ADJUSTED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": clip_res.get("spoken", "Clip Gain aplicado."),
        "details": {"scope": "WORD_CLIP", "line_id": line.id, "start_word_id": w_ids[ia], "end_word_id": w_ids[ib], "delta_db": eff_delta, "preview_mode": preview_info.get("mode")},
    })
    state.auto_save()
    return {**clip_res, "hit_limit": False, "limit_spoken": "", "preview": preview_info, "project": state.project.model_dump()}


def adjust_volume_selected_lines(
    req: ScriptAdjustVolumeRequest, line: Optional[DialogueLine], delta_db: Optional[float], abs_gain_db: Optional[float],
) -> Dict[str, Any]:
    sel_ids = [lid for lid in (req.line_ids or []) if lid]
    target_lines: List[DialogueLine] = [
        ln for act in state.project.acts for sc in act.scenes for ln in sc.lines if ln.id in sel_ids
    ]
    if not target_lines and line is not None:
        target_lines = [line]
    def _line_or_tracks_will_change(ln: DialogueLine) -> bool:
        gains_to_check = [float(ln.gain_db)] + [float(t.gain_db) for t in (ln.voice_tracks or [])]
        return any(
            abs(clamp_gain_db(abs_gain_db if abs_gain_db is not None else (g + float(delta_db or 0.0))) - g) > 1e-4
            for g in gains_to_check
        )

    any_changed = any(_line_or_tracks_will_change(ln) for ln in target_lines)
    if any_changed:
        sel_key = ",".join(ln.id for ln in target_lines)
        state.push_undo(
            f"Ajuste de volume em {len(target_lines)} fala(s) selecionada(s)",
            coalesce_key=build_undo_coalesce_key("vol_lines", sel_key, "gain"),
        )
    applied_results = [apply_gain_to_line_or_speaker(ln, delta_db=delta_db, abs_gain_db=abs_gain_db, mark_explicit=True) for ln in target_lines]
    new_gains = [r[1] for r in applied_results]
    effective_gains = [g for ln in target_lines for g in collect_line_effective_gains(ln)]
    any_changed = any_changed or any(r[2] for r in applied_results)
    ref_gain = new_gains[0] if new_gains else (float(line.gain_db) if line else 0.0)
    hit_limit, limit_spoken = compute_gain_limit_flags(effective_gains or new_gains, delta_db, abs_gain_db)
    clear_peaks_cache()
    state.audio_engine.invalidate_mix_cache()
    preview_info = {}
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        preview_info = state.audio_engine.refresh_active_playback_or_preview(
            state.project, line_id=line.id if line else (target_lines[0].id if target_lines else None), word_id=req.word_id,
        )
    spoken = limit_spoken or f"Volume ajustado em {len(target_lines)} fala(s) selecionada(s) ({ref_gain:+.1f} dB)."
    state.telemetry.record_event({
        "category": "VOLUME_ADJUSTED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"scope": "SELECTED_LINES", "line_ids": [ln.id for ln in target_lines], "modified_count": len(target_lines), "delta_db": delta_db, "gain_db": ref_gain, "hit_limit": hit_limit, "preview_mode": preview_info.get("mode")},
    })
    if any_changed:
        state.auto_save()
    return {
        "ok": True, "scope": "SELECTED_LINES", "modified_count": len(target_lines),
        "line_ids": [ln.id for ln in target_lines], "gain_db": ref_gain,
        "hit_limit": hit_limit, "limit_spoken": limit_spoken, "preview": preview_info,
        "spoken": spoken, "project": state.project.model_dump(),
    }


def adjust_volume_single_line(
    req: ScriptAdjustVolumeRequest,
    line: DialogueLine,
    line_spks: List[str],
    is_chorus_line: bool,
    delta_db: Optional[float],
    abs_gain_db: Optional[float],
) -> Dict[str, Any]:
    focused_chorus_spk: Optional[str] = None
    if is_chorus_line and line.last_generated_speaker:
        cand_spk = line.last_generated_speaker.strip().upper()
        if cand_spk in line_spks and any((t.speaker or "").strip().upper() == cand_spk for t in line.voice_tracks):
            focused_chorus_spk = cand_spk
    if focused_chorus_spk:
        matched = [t for t in line.voice_tracks if (t.speaker or "").strip().upper() == focused_chorus_spk]
        will_chg = any(abs(clamp_gain_db(abs_gain_db if abs_gain_db is not None else (float(t.gain_db) + float(delta_db or 0.0))) - float(t.gain_db)) > 1e-4 for t in matched)
    else:
        trks = line.voice_tracks or []
        base_g = float((line.get_active_track() or trks[0]).gain_db) if trks else float(line.gain_db)
        new_base_g = clamp_gain_db(abs_gain_db if abs_gain_db is not None else (base_g + float(delta_db or 0.0)))
        will_chg = abs(new_base_g - float(line.gain_db)) > 1e-4 or any(
            abs(clamp_gain_db(abs_gain_db if abs_gain_db is not None else (float(t.gain_db) + float(delta_db or 0.0))) - float(t.gain_db)) > 1e-4
            for t in trks
        )
    if will_chg:
        state.push_undo(f"Ajuste de volume na fala de {line.speaker}", coalesce_key=build_undo_coalesce_key("vol_line", line.id, "gain"))
    old_g, new_g, changed = apply_gain_to_line_or_speaker(
        line, delta_db=delta_db, abs_gain_db=abs_gain_db, target_speaker=focused_chorus_spk, mark_explicit=True,
    )
    eff_gains = collect_line_effective_gains(line, target_speaker=focused_chorus_spk)
    hit_limit, limit_spoken = compute_gain_limit_flags(eff_gains, delta_db, abs_gain_db)
    clear_peaks_cache()
    state.audio_engine.invalidate_mix_cache()
    preview_info = {}
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        preview_info = state.audio_engine.refresh_active_playback_or_preview(state.project, line_id=line.id, word_id=req.word_id)
    target_label = focused_chorus_spk or line.speaker
    spoken = limit_spoken or f"Volume da fala de {target_label}: {new_g:+.1f} dB."
    state.telemetry.record_event({
        "category": "VOLUME_ADJUSTED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": spoken,
        "details": {"scope": "SINGLE_LINE", "line_id": line.id, "speaker": target_label, "old_gain_db": old_g, "gain_db": new_g, "delta_db": delta_db, "hit_limit": hit_limit, "preview_mode": preview_info.get("mode")},
    })
    if changed:
        state.auto_save()
    return {
        "ok": True, "scope": "SINGLE_LINE", "modified_count": 1, "line_id": line.id,
        "speaker": target_label, "gain_db": new_g, "hit_limit": hit_limit,
        "limit_spoken": limit_spoken, "preview": preview_info, "spoken": spoken,
        "project": state.project.model_dump(),
    }
