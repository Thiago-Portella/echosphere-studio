# Role: service
"""Mixin de orquestração e commit final da geração de fala (`generate_dialogue_line`)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Optional

from backend.models.project import PluginInstance, ProjectModel
from backend.services.elevenlabs.dialogue_gen_prep_service import prepare_dialogue_generation
from backend.services.elevenlabs.dialogue_gen_synth_service import execute_dialogue_synthesis
from backend.services.elevenlabs.dialogue_track_builder_service import (
    resolve_track_spatial_and_fx,
    upsert_dialogue_voice_track,
)
from backend.services.elevenlabs_anchor_policy import (
    build_aligned_word_tokens,
    collect_scene_anchored_word_ids,
)
from backend.services.elevenlabs_chorus_policy import (
    choose_chorus_root_track,
    resolve_effective_line_speakers,
    select_chorus_track_for_speaker,
)


def _sync_chorus_and_root_line(
    svc: Any, project: ProjectModel, prep: Any, synth: Any, force_new_take: bool
) -> tuple[int, int]:
    scene, line, cast, target_spk = prep.scene, prep.line, prep.cast, prep.target_spk
    old_duration_ms = max(200, line.end_ms - line.start_ms)

    line.last_char_cost = synth.char_cost
    line.generation_source = (
        "ELEVENLABS_CACHE"
        if synth.cache_hit
        else ("ELEVENLABS_SIM_OFFLINE" if synth.used_offline_fallback else "ELEVENLABS_API")
    )

    effective_speakers = resolve_effective_line_speakers(line)
    ready_track_ids = {
        t.id
        for t in (line.voice_tracks or [])
        if t.audio_file_path and Path(t.audio_file_path).exists() and not str(t.audio_file_path).endswith("demo_synth.wav")
    }
    prev_active_track_id = line.active_track_id
    target_track = select_chorus_track_for_speaker(line, target_spk, effective_speakers, ready_track_ids)
    should_promote_root, keep_root_track = choose_chorus_root_track(
        line, target_track.id if target_track is not None else None,
        synth.audio_duration_ms, prev_active_track_id, effective_speakers, ready_track_ids,
    )

    if should_promote_root:
        svc._apply_word_timings_preserving_anchors(scene, line, synth.word_timings_rel_ms, project=project)
        track_words = [w.model_copy(deep=True) for w in line.words]
    else:
        anchored_ids = collect_scene_anchored_word_ids(scene, project=project)
        track_words = build_aligned_word_tokens(
            line.id, line.start_ms, line.words, synth.word_timings_rel_ms, anchored_ids
        )

    preset_val, pan_val, gain_db_val, fx_copy = resolve_track_spatial_and_fx(line, cast)
    target_track = upsert_dialogue_voice_track(
        line=line, target_track=target_track, cast=cast, target_spk=target_spk,
        wav_cache_path=synth.wav_cache_path, cache_hash=synth.cache_hash,
        audio_duration_ms=synth.audio_duration_ms, track_words=track_words,
        force_new_take=force_new_take, preset_val=preset_val,
        pan_val=pan_val, gain_db_val=gain_db_val, fx_copy=fx_copy,
    )
    line.chorus_alignment_mode = None

    if len(effective_speakers) > 1:
        for trk in line.voice_tracks:
            if trk.id == target_track.id or trk.id in ready_track_ids:
                trk.enabled = True
        line.is_multi_track = len(line.get_enabled_tracks()) > 1

    effective_duration_ms = max(
        [synth.audio_duration_ms]
        + [int(t.duration_ms) for t in line.get_enabled_tracks() if getattr(t, "duration_ms", 0)]
    )
    delta_ms = effective_duration_ms - old_duration_ms
    line.end_ms = line.start_ms + effective_duration_ms

    if should_promote_root:
        line.active_track_id = target_track.id
        line.audio_path = str(synth.wav_cache_path)
        line.cache_hash = synth.cache_hash
        line.words = list(line.words)
        if not line.spatial_explicitly_set:
            line.spatial_preset = getattr(cast, "spatial_preset", line.spatial_preset)
            line.pan, line.gain_db = pan_val, gain_db_val
        if not line.fx_explicitly_set:
            line.fx_chain = (
                [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]
                if hasattr(cast, "fx_chain") and cast.fx_chain
                else []
            )
    elif keep_root_track is not None:
        line.active_track_id = keep_root_track.id
        if keep_root_track.id != prev_active_track_id:
            if keep_root_track.audio_file_path:
                line.audio_path = keep_root_track.audio_file_path
            line.cache_hash = keep_root_track.cache_hash
            if keep_root_track.words:
                line.words = [w.model_copy(deep=True) for w in keep_root_track.words]

    return delta_ms, effective_duration_ms


class DialogueGenCommitMixin:
    """Orquestra geração de fala, commit em coro, ripple, playback e telemetria."""

    def generate_dialogue_line(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        force_new_take: bool = False,
        auto_play: bool = True,
        active_panel: str = "SCRIPT",
        speaker: Optional[str] = None,
        target_speaker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Gera ou recupera do cache SHA-256 o áudio e alinhamento de uma fala."""
        t0 = time.perf_counter()
        prep, prep_err = prepare_dialogue_generation(
            self, project, line_id, force_new_take, speaker, target_speaker
        )
        if prep_err is not None or prep is None:
            return prep_err or {"ok": False, "spoken": "Fala não encontrada no roteiro."}

        synth, synth_err = execute_dialogue_synthesis(self, prep, force_new_take, active_panel)
        if synth_err is not None or synth is None:
            return synth_err or {"ok": False, "spoken": "Falha ao sintetizar fala."}

        line, cast, target_spk = prep.line, prep.cast, prep.target_spk
        delta_ms, _ = _sync_chorus_and_root_line(self, project, prep, synth, force_new_take)

        line.last_generated_speaker = target_spk
        project.last_generated_speaker = target_spk

        if abs(delta_ms) > 10:
            self._ripple_subsequent_lines(project, line.id, delta_ms)

        wav_str = str(synth.wav_cache_path)
        if wav_str in self.audio_engine._wav_ram_cache:
            del self.audio_engine._wav_ram_cache[wav_str]
        self.audio_engine._load_wav_cached(wav_str)
        line.acoustic_markers = []

        self.audio_engine.invalidate_mix_cache()
        if auto_play:
            self.audio_engine.play_story_from_cursor(
                project, cursor_ms=line.start_ms, mode="LINE_ONLY",
                line_id=line.id, word_id=line.words[0].id if line.words else None,
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        spoken = (
            f"Novo take de interpretação gerado para a fala de {target_spk}."
            if force_new_take
            else f"Fala de {target_spk} sintetizada na ElevenLabs."
        )
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CACHE_HIT" if synth.cache_hit else "ELEVENLABS_SYNTHESIS",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": line.start_ms,
                "is_playing": auto_play,
                "summary": spoken,
                "details": {
                    "line_id": line.id, "speaker": target_spk, "target_speaker": target_spk,
                    "voice_id": cast.voice_id, "voice_name": cast.voice_name,
                    "model_id": prep.model_id,
                    "quality_mode": project.settings.elevenlabs_quality_mode,
                    "emotion_cue": line.emotion_cue,
                    "stability": prep.stability, "similarity_boost": prep.similarity, "style": prep.style,
                    "cache_hit": synth.cache_hit, "force_new_take": force_new_take,
                    "cache_hash": synth.cache_hash,
                    "used_offline_fallback": synth.used_offline_fallback,
                    "tier_fallback_voice_name": synth.tier_fallback_voice_name,
                    "api_error_note": synth.api_error_note,
                    "char_cost": synth.char_cost, "credits_charged": synth.credits_charged,
                    "previous_text_sent_free": bool(prep.previous_text),
                    "next_text_sent_free": bool(prep.next_text),
                    "audio_duration_ms": synth.audio_duration_ms, "ripple_delta_ms": delta_ms,
                    "words_aligned_count": len(line.words), "elapsed_ms": elapsed_ms,
                    "wav_path": wav_str, "last_generated_speaker": target_spk,
                },
            }
        )
        return {
            "ok": True, "line_id": line.id, "speaker": target_spk, "target_speaker": target_spk,
            "voice_id": cast.voice_id, "voice_name": cast.voice_name,
            "cache_hit": synth.cache_hit, "used_offline_fallback": synth.used_offline_fallback,
            "cache_hash": synth.cache_hash, "char_cost": synth.char_cost,
            "credits_charged": synth.credits_charged, "duration_ms": synth.audio_duration_ms,
            "ripple_delta_ms": delta_ms, "elapsed_ms": elapsed_ms, "spoken": spoken,
        }
