# Role: service
"""Mixin de serviço para calibração e alinhamento elástico de coro multi-personagem."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf

from backend.engine.audio.chorus_breath_cut_policy import (
    apply_chorus_fade_edges_stereo,
    build_chorus_word_groups,
    build_synced_canonical_words,
    calibrate_track_words_acoustic_onset,
    compute_macro_phrase_splits_and_breaths,
    detect_segment_acoustic_onset_samp,
    find_chorus_quiet_zero_crossing,
    has_clear_acoustic_valley_across_tracks,
)
from backend.engine.audio.chorus_warp_policy import (
    compute_chorus_onset_schedule,
    stitch_aligned_chorus_track,
    warp_macro_phrases_for_chorus,
)
from backend.engine.audio.waveform_splice_policy import ms_int, sanitize_word_tokens
from backend.models.project import DialogueLine, ProjectModel, VoiceTrack, WordToken


def _shift_words_to_base(raw_words: List[WordToken], t_base: int, first_rel_ref: int) -> List[WordToken]:
    out = sanitize_word_tokens(raw_words, t_base)
    if out and (out[0].start_ms < t_base or (out[0].start_ms - t_base) > 1200):
        shift_ms = (t_base + first_rel_ref) - out[0].start_ms
        for w in out:
            w.start_ms = max(t_base, w.start_ms + shift_ms)
            w.end_ms = max(w.start_ms + 40, w.end_ms + shift_ms)
    return out


class ChorusAlignMixin:
    """Alinha fisicamente takes vocais de falas coletivas por frases ou sub-blocos."""

    def _find_quiet_zero_crossing(self, sig: np.ndarray, min_ms: float, max_ms: float) -> int:
        return find_chorus_quiet_zero_crossing(sig, self.sr, min_ms, max_ms)

    @staticmethod
    def _apply_fade_edges_stereo(seg: np.ndarray, sr: int, fade_ms: float = 12.0) -> np.ndarray:
        return apply_chorus_fade_edges_stereo(seg, sr, fade_ms=fade_ms)

    def _detect_segment_acoustic_onset_samp(self, seg: np.ndarray, expected_samp: int, max_search_ms: float = 220.0) -> int:
        return detect_segment_acoustic_onset_samp(seg, self.sr, expected_samp, max_search_ms=max_search_ms)

    def _calibrate_track_words_from_cache_and_audio(
        self, src_path: str, sig: np.ndarray, src_w: List[WordToken], t_base: int,
    ) -> List[WordToken]:
        safe_base = max(0, ms_int(t_base, 0))
        out_w = sanitize_word_tokens(src_w, safe_base)
        if not out_w:
            return out_w
        p_obj = Path(src_path) if src_path else None
        is_offline_synth = bool(p_obj and p_obj.name.startswith("offline_"))
        has_valid_meta_json = False
        if p_obj and not is_offline_synth and p_obj.with_suffix(".json").exists():
            try:
                m_words = json.loads(p_obj.with_suffix(".json").read_text(encoding="utf-8")).get("words") or []
                if len(m_words) == len(out_w):
                    dur_wav_ms = max(200, int(round(sig.shape[0] * 1000.0 / self.sr)))
                    for idx, mw in enumerate(m_words):
                        rs = max(0, min(dur_wav_ms - 40, ms_int(mw.get("rel_start_ms", 0), 0)))
                        re_ms = max(rs + 40, min(dur_wav_ms, ms_int(mw.get("rel_end_ms", rs + 80), rs + 80)))
                        out_w[idx].start_ms, out_w[idx].end_ms = safe_base + rs, safe_base + re_ms
                    has_valid_meta_json = True
            except (OSError, ValueError, TypeError) as exc:
                __import__("logging").getLogger(__name__).debug("Falha ao ler metadados de alinhamento de %s: %s", p_obj, exc)
        return calibrate_track_words_acoustic_onset(sig, self.sr, out_w, safe_base, is_offline_synth, has_valid_meta_json)

    def _has_clear_acoustic_valley_across_tracks(self, track_raws: List[np.ndarray], track_words_list: List[List[WordToken]], s0: int, w_idx: int) -> bool:
        return has_clear_acoustic_valley_across_tracks(self.sr, track_raws, track_words_list, s0, w_idx)

    @classmethod
    def _build_chorus_word_groups(
        cls, words: List[WordToken], idx_a: int, idx_b: int, technique: str,
        track_raws: Optional[List[np.ndarray]] = None, track_words_list: Optional[List[List[WordToken]]] = None,
        s0: int = 0, engine_self: Optional[Any] = None,
    ) -> List[Tuple[int, int]]:
        sr = int(getattr(engine_self, "sr", 44100) or 44100)
        return build_chorus_word_groups(words, idx_a, idx_b, technique, sr=sr, track_raws=track_raws, track_words_list=track_words_list, s0=s0)

    def _restore_original_chorus_takes(
        self, project: ProjectModel, line: DialogueLine, enabled_tracks: List[VoiceTrack],
        words: List[WordToken], old_end_ms: int, auto_play: bool,
    ) -> Dict[str, Any]:
        line_s = max(0, ms_int(line.start_ms, 0))
        first_rel_ref = max(0, min(500, (ms_int(words[0].start_ms, line_s) - line_s) if words else 80))
        for trk in enabled_tracks:
            if trk.unaligned_audio_path and Path(trk.unaligned_audio_path).exists():
                trk.audio_file_path = trk.audio_path = trk.unaligned_audio_path
                raw_u = self._load_wav_cached(str(trk.unaligned_audio_path))
                if trk.unaligned_words:
                    t_base = max(0, line_s + ms_int(getattr(trk, "time_offset_ms", 0), 0))
                    u_words = _shift_words_to_base(trk.unaligned_words, t_base, first_rel_ref)
                    if raw_u is not None and raw_u.shape[0] > 0:
                        u_words = self._calibrate_track_words_from_cache_and_audio(str(trk.unaligned_audio_path), raw_u, u_words, t_base)
                        trk.unaligned_words = [w.model_copy(deep=True) for w in u_words]
                    trk.words = u_words
                if trk.unaligned_duration_ms > 0:
                    trk.duration_ms = trk.unaligned_duration_ms
        active_trk = line.get_active_track() or enabled_tracks[0]
        if active_trk and active_trk.audio_file_path:
            line.audio_path = active_trk.audio_file_path
        if active_trk and active_trk.words:
            line.words = sanitize_word_tokens(active_trk.words, line_s)
        line_e = max(line_s, ms_int(line.end_ms, line_s))
        max_dur = max((ms_int(t.duration_ms, 0) for t in enabled_tracks), default=line_e - line_s)
        line.end_ms, line.chorus_alignment_mode = max(line_s + 200, line_s + max_dur), None
        if line.end_ms - old_end_ms != 0:
            self._ripple_subsequent_lines(project, line.id, line.end_ms - old_end_ms)
        self.invalidate_mix_cache()
        if auto_play:
            self.play_story_from_cursor(project, cursor_ms=line_s, mode="LINE_ONLY", line_id=line.id, word_id=line.words[0].id if line.words else None)
        return {"ok": True, "line_id": line.id, "technique": "ORIGINAL", "scope": "FULL_LINE", "spoken": f"Alinhamento de coro removido em {line.speaker}: takes originais restaurados."}

    def _load_chorus_source_tracks(
        self, line: DialogueLine, enabled_tracks: List[VoiceTrack], words: List[WordToken],
    ) -> Tuple[List[VoiceTrack], List[np.ndarray], List[List[WordToken]], List[bool]]:
        valid_tracks, track_raws, track_words_list, track_is_offline = [], [], [], []
        line_s = max(0, ms_int(line.start_ms, 0))
        first_rel_ref = max(0, min(500, (ms_int(words[0].start_ms, line_s) - line_s) if words else 80))
        for trk in enabled_tracks:
            src_path = trk.unaligned_audio_path if (trk.unaligned_audio_path and Path(trk.unaligned_audio_path).exists()) else (trk.audio_file_path or getattr(trk, "audio_path", None) or "")
            raw_t = self._load_wav_cached(str(src_path))
            if raw_t is None or raw_t.shape[0] == 0:
                continue
            raw_t = np.nan_to_num(np.asarray(raw_t, dtype=np.float32), nan=0.0, posinf=0.98, neginf=-0.98)
            raw_t = np.column_stack([raw_t, raw_t]) if raw_t.ndim == 1 else raw_t
            src_w_orig = trk.unaligned_words if (trk.unaligned_words and len(trk.unaligned_words) == len(words)) else (trk.words if (trk.words and len(trk.words) == len(words)) else words)
            t_base = max(0, line_s + ms_int(getattr(trk, "time_offset_ms", 0), 0))
            src_w = _shift_words_to_base(src_w_orig, t_base, first_rel_ref)
            src_w = self._calibrate_track_words_from_cache_and_audio(str(src_path), raw_t, src_w, t_base)
            trk.unaligned_words = [w.model_copy(deep=True) for w in src_w]
            valid_tracks.append(trk)
            track_raws.append(raw_t)
            track_words_list.append(src_w)
            track_is_offline.append(Path(str(src_path)).name.startswith("offline_"))
        return valid_tracks, track_raws, track_words_list, track_is_offline

    def align_multi_track_chorus(
        self, project: ProjectModel, line_id: str, technique: Optional[str] = None, direction: int = 1,
        start_word_id: Optional[str] = None, end_word_id: Optional[str] = None, auto_play: bool = False,
    ) -> Dict[str, Any]:
        """Alinha fisicamente takes de fala coletiva por frases (PHRASES) ou sub-blocos (SUBBLOCKS)."""
        _, line = self.find_line_by_id(project, line_id)
        if not line:
            return {"ok": False, "spoken": "Fala não encontrada para alinhar."}
        enabled_tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled and (t.audio_file_path or getattr(t, "audio_path", None))]
        if len(enabled_tracks) < 2:
            return {"ok": False, "line_id": line.id, "spoken": "Esta fala possui apenas 1 faixa de voz ativa. O alinhamento de coro requer 2 ou mais personagens com voz gerada."}
        words = list(line.words or [])
        if not words:
            return {"ok": False, "line_id": line.id, "spoken": "Fala sem palavras alinhadas."}

        idx_map = {w.id: idx for idx, w in enumerate(words)}
        if start_word_id and end_word_id and start_word_id in idx_map and end_word_id in idx_map:
            idx_a, idx_b = min(idx_map[start_word_id], idx_map[end_word_id]), max(idx_map[start_word_id], idx_map[end_word_id])
        else:
            idx_a, idx_b = 0, len(words) - 1
        is_full_line = idx_a == 0 and idx_b == len(words) - 1

        req_tech = (technique or "").strip().upper()
        curr_mode = (getattr(line, "chorus_alignment_mode", None) or "").upper()
        if req_tech in ("PHRASES", "SUBBLOCKS", "ORIGINAL"):
            resolved_tech = req_tech
        else:
            resolved_tech = ["PHRASES", "SUBBLOCKS"][(["PHRASES", "SUBBLOCKS"].index(curr_mode) + (1 if direction >= 0 else -1)) % 2] if curr_mode in ("PHRASES", "SUBBLOCKS") else "PHRASES"

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        s0 = max(0, ms_int(line.start_ms, 0))
        old_end_ms = max(s0, ms_int(line.end_ms, s0))
        for trk in enabled_tracks:
            cur_p = trk.audio_file_path or getattr(trk, "audio_path", None) or ""
            if (not trk.unaligned_audio_path or not Path(trk.unaligned_audio_path).exists()) and cur_p and Path(cur_p).exists():
                trk.unaligned_audio_path = str(cur_p)
                trk.unaligned_words = sanitize_word_tokens(trk.words or words, s0)
                trk.unaligned_duration_ms = ms_int(trk.duration_ms, old_end_ms - s0)

        if resolved_tech == "ORIGINAL":
            return self._restore_original_chorus_takes(project, line, enabled_tracks, words, old_end_ms, auto_play)

        valid_tracks, track_raws, track_words_list, track_is_offline = self._load_chorus_source_tracks(line, enabled_tracks, words)
        if len(valid_tracks) < 2:
            return {"ok": False, "line_id": line.id, "spoken": "Não há áudios suficientes nas faixas para alinhar."}

        n_tracks = len(valid_tracks)
        groups = self._build_chorus_word_groups(words, idx_a, idx_b, resolved_tech, track_raws=track_raws, track_words_list=track_words_list, s0=s0, engine_self=self)
        macro_phrases = list(groups) if resolved_tech == "PHRASES" else self._build_chorus_word_groups(words, idx_a, idx_b, "PHRASES", track_raws=track_raws, track_words_list=track_words_list, s0=s0, engine_self=self)
        split_samps, lead_breath_segs, lead_breath_onsets = compute_macro_phrase_splits_and_breaths(track_raws, track_words_list, macro_phrases, idx_a, idx_b, len(words), s0, self.sr)
        seg_list, onset_samps, macro_word_rel_spans = warp_macro_phrases_for_chorus(track_raws, track_words_list, track_is_offline, split_samps, macro_phrases, groups, resolved_tech, s0, self.sr)
        has_lead_breath, breath_target_onset_samp, macro_onset_positions, aligned_region_end_samp = compute_chorus_onset_schedule(
            seg_list, onset_samps, split_samps, macro_phrases, track_words_list, lead_breath_segs, lead_breath_onsets, idx_a, self.sr
        )

        ts_ms, mirror_dir = int(time.time() * 1000), self.base_dir / "assets" / "elevenlabs_cache" / "takes"
        mirror_dir.mkdir(parents=True, exist_ok=True)
        for ti, trk in enumerate(valid_tracks):
            out_buf, tw = stitch_aligned_chorus_track(
                track_raws[ti], track_words_list[ti], split_samps[ti], seg_list[ti], onset_samps[ti],
                macro_word_rel_spans[ti], macro_phrases, macro_onset_positions, aligned_region_end_samp,
                has_lead_breath, lead_breath_segs[ti], lead_breath_onsets[ti], breath_target_onset_samp, idx_a, idx_b, s0, self.sr,
            )
            dest_path = audio_dir / f"take_{line.id}_{trk.id}_aligned_{ts_ms + ti}.wav"
            sf.write(str(dest_path), out_buf, self.sr, subtype="FLOAT")
            sf.write(str(mirror_dir / dest_path.name), out_buf, self.sr, subtype="FLOAT")
            self._wav_ram_cache[str(dest_path)] = out_buf
            trk.audio_file_path = trk.audio_path = str(dest_path)
            trk.cache_hash, trk.duration_ms, trk.words = None, int(round(out_buf.shape[0] * 1000.0 / self.sr)), tw

        line.words = build_synced_canonical_words(words, [t.words for t in valid_tracks], s0)
        if not is_full_line and getattr(project, "selection_start_ms", None) is not None and getattr(project, "selection_end_ms", None) is not None:
            project.selection_start_ms = s0 if idx_a == 0 else ms_int(line.words[idx_a].start_ms, s0)
            project.selection_end_ms = ms_int(line.words[idx_b].end_ms, s0)
        active_trk = line.get_active_track() or valid_tracks[0]
        if active_trk:
            line.audio_path, line.cache_hash = active_trk.audio_file_path, None
        max_dur_ms = max((ms_int(t.duration_ms, 0) for t in valid_tracks), default=old_end_ms - s0)
        line.end_ms = max(s0 + 200, s0 + max_dur_ms)
        line.chorus_alignment_mode, line.generation_source = resolved_tech, f"CHORUS_ALIGN_{resolved_tech}"
        if line.end_ms - old_end_ms != 0:
            self._ripple_subsequent_lines(project, line.id, line.end_ms - old_end_ms)
        self.invalidate_mix_cache()

        tech_label = "Técnica 1 (Alinhamento por Frases)" if resolved_tech == "PHRASES" else "Técnica 3 (Sub-blocos curtos de 2 a 3 palavras)"
        scope_label = f'trecho "{words[idx_a].text} ... {words[idx_b].text}" ({idx_b - idx_a + 1} palavras)' if not is_full_line else f"fala inteira ({len(words)} palavras, {len(groups)} blocos)"
        play_start_ms = s0 if idx_a == 0 else ms_int(line.words[idx_a].start_ms, s0)
        play_dur_ms = None if is_full_line else max(100, ms_int(line.words[idx_b].end_ms, play_start_ms) - play_start_ms)
        if auto_play:
            self.play_story_from_cursor(project, cursor_ms=play_start_ms, duration_ms=play_dur_ms, mode="LINE_ONLY", line_id=line.id, word_id=line.words[idx_a].id)
        return {
            "ok": True, "line_id": line.id, "technique": resolved_tech, "technique_label": tech_label,
            "scope": "FULL_LINE" if is_full_line else "SELECTION", "start_word_index": idx_a, "end_word_index": idx_b,
            "group_count": len(groups), "track_count": n_tracks, "play_start_ms": play_start_ms,
            "play_duration_ms": play_dur_ms or (line.end_ms - s0),
            "spoken": f"Coro alinhado com {tech_label} no {scope_label} para {n_tracks} vozes.",
        }
