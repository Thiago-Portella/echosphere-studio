# Role: service
"""Mixin de orquestração de regeneração e emenda de trecho (`regenerate_line_segment`)."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from backend.models.project import ProjectModel, WordToken
from backend.services.elevenlabs.segment_regen_prep_service import (
    SegmentRegenPrep,
    prepare_segment_regeneration,
)
from backend.services.elevenlabs.segment_regen_splice_adapter import (
    SegmentSpliceOutput,
    splice_regenerated_segment_wav,
)
from backend.services.elevenlabs.segment_regen_synth_service import (
    SegmentSynthResult,
    synthesize_segment_audio,
)
from backend.services.elevenlabs_anchor_policy import (
    collect_scene_anchored_word_ids,
    relocate_lost_word_anchors,
)
from backend.services.elevenlabs_segment_policy import reconstruct_spliced_segment_words


def _commit_spliced_segment(
    svc: Any,
    project: ProjectModel,
    prep: SegmentRegenPrep,
    synth: SegmentSynthResult,
    splice: SegmentSpliceOutput,
) -> List[WordToken]:
    line = prep.line
    scene = prep.scene
    track = prep.track
    words = prep.words
    trk_words = splice.trk_words
    i, j = prep.i, prep.j

    is_primary_track = (
        (track is None)
        or (len(line.voice_tracks) <= 1)
        or (track.id == line.active_track_id)
        or not line.audio_path
    )
    base_abs_ms = line.start_ms + splice.t_offset_ms
    mid_start_ms = splice.mid_start_samp * 1000.0 / svc.sr
    anchored_ids = collect_scene_anchored_word_ids(scene, project=project) if is_primary_track else set()
    seg_id_prefix = f"{line.id}-w-seg-{splice.ts_ms % 100000}-"

    if is_primary_track:
        if len(trk_words) == len(words):
            line_base_words = [
                WordToken(
                    id=lw.id,
                    text=lw.text,
                    start_ms=tw.start_ms,
                    end_ms=tw.end_ms,
                    confidence=tw.confidence,
                    deleted=lw.deleted,
                )
                for lw, tw in zip(words, trk_words)
            ]
        else:
            line_base_words = [w.model_copy(deep=True) for w in words]
        new_line_words, old_sel_line, new_mid_tokens = reconstruct_spliced_segment_words(
            line_base_words,
            i,
            j,
            splice.seg_timings,
            base_abs_ms,
            mid_start_ms,
            splice.trim_s_ms,
            splice.delta_ms,
            anchored_ids,
            seg_id_prefix,
        )
        new_track_words = [w.model_copy(deep=True) for w in new_line_words]
        before_l, after_l = new_line_words[:i], new_line_words[i + len(new_mid_tokens) :]
        fb_start = after_l[0].id if after_l else (before_l[-1].id if before_l else None)
        fb_end = before_l[-1].id if before_l else (after_l[0].id if after_l else None)
        relocate_lost_word_anchors(
            scene, old_sel_line, new_mid_tokens, fallback_start=fb_start, fallback_end=fb_end, project=project
        )
    else:
        new_track_words, _, new_mid_tokens = reconstruct_spliced_segment_words(
            trk_words,
            i,
            j,
            splice.seg_timings,
            base_abs_ms,
            mid_start_ms,
            splice.trim_s_ms,
            splice.delta_ms,
            set(),
            seg_id_prefix,
        )
        new_line_words = []

    line.last_generated_speaker = prep.target_spk
    project.last_generated_speaker = prep.target_spk
    if track is not None:
        track.audio_file_path = str(splice.dest_path)
        track.audio_path = str(splice.dest_path)
        track.cache_hash = None
        track.duration_ms = splice.new_dur_ms
        track.words = list(new_track_words)
        track.unaligned_audio_path = None
        track.unaligned_words = []
        track.unaligned_duration_ms = 0
    line.chorus_alignment_mode = None

    old_end_ms = line.end_ms
    if is_primary_track:
        line.audio_path = str(splice.dest_path)
        line.cache_hash = None
        line.words = [w.model_copy(deep=True) for w in new_line_words]
        if len(line.voice_tracks) > 1:
            max_trk_end = max(
                [splice.new_dur_ms]
                + [
                    int(getattr(t, "time_offset_ms", 0) or 0) + int(t.duration_ms or 0)
                    for t in (line.voice_tracks or [])
                    if getattr(t, "enabled", True)
                ]
            )
            line.end_ms = max(line.start_ms + 200, line.start_ms + max_trk_end)
        else:
            line.end_ms = max(line.start_ms + 200, line.end_ms + splice.delta_ms)
        line.acoustic_markers = []
    else:
        max_trk_end = max(
            (
                int(getattr(t, "time_offset_ms", 0) or 0) + int(t.duration_ms or 0)
                for t in line.voice_tracks
                if getattr(t, "enabled", True)
            ),
            default=splice.new_dur_ms,
        )
        line.end_ms = max(line.start_ms + 200, line.start_ms + max_trk_end)

    line.generation_source = "SEGMENT_SPLICE"
    line.last_char_cost = synth.char_cost

    line_delta_ms = line.end_ms - old_end_ms
    if line_delta_ms != 0:
        svc._ripple_subsequent_lines(project, line.id, line_delta_ms)
    svc.audio_engine.invalidate_mix_cache()
    return new_mid_tokens


class SegmentRegenMixin:
    """Regenera trechos específicos de palavras e emenda com preservação de âncoras."""

    _LEADING_TAGS_RE = re.compile(r"^\s*((?:\[[^\]]*\]\s*)+)")

    @staticmethod
    def _strip_audio_tags(text: str) -> str:
        return " ".join(re.sub(r"\[[^\]]*\]", " ", text or "").split())

    def regenerate_line_segment(
        self,
        project: ProjectModel,
        line_id: str,
        start_word_id: str,
        end_word_id: str,
        force_new_take: bool = False,
        speaker: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        """Regenera apenas as palavras `[start_word_id..end_word_id]` e emenda na fala."""
        t0 = time.perf_counter()
        prep, prep_res = prepare_segment_regeneration(
            self, project, line_id, start_word_id, end_word_id, force_new_take, speaker, active_panel
        )
        if prep_res is not None or prep is None:
            return prep_res or {"ok": False, "spoken": "Falha ao preparar regeneração de trecho."}

        synth, synth_err = synthesize_segment_audio(self, prep, force_new_take)
        if synth_err is not None or synth is None:
            return synth_err or {"ok": False, "spoken": "Falha ao sintetizar trecho."}

        splice, splice_err = splice_regenerated_segment_wav(self, prep, synth)
        if splice_err is not None or splice is None:
            return splice_err or {"ok": False, "spoken": "Falha ao emendar trecho."}

        new_mid_tokens = _commit_spliced_segment(self, project, prep, synth, splice)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        seg_spoken_text = self._strip_audio_tags(prep.segment_text)
        spoken = f'Trecho "{seg_spoken_text}" de {prep.target_spk} regenerado e emendado na fala.'
        return {
            "ok": True,
            "line_id": prep.line.id,
            "speaker": prep.target_spk,
            "segment_text": prep.segment_text,
            "word_count": len(new_mid_tokens),
            "start_word_index": prep.i,
            "end_word_index": prep.j,
            "char_cost": synth.char_cost,
            "credits_charged": synth.credits_charged,
            "cache_hit": synth.cache_hit,
            "cache_hash": prep.cache_hash,
            "used_offline_fallback": synth.used_offline_fallback,
            "api_error_note": synth.api_error_note,
            "delta_ms": splice.delta_ms,
            "take_path": str(splice.dest_path),
            "segment_cache_path": str(synth.wav_cache_path),
            "previous_text_sent_free": bool(prep.previous_text),
            "next_text_sent_free": bool(prep.next_text),
            "elapsed_ms": elapsed_ms,
            "spoken": spoken,
        }
