# Role: service
"""Mixin de serviço para reprodução da história a partir do cursor nos modos isolado e contínuo."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.audio.playback_cursor_policy import (
    build_continuous_playback_response,
    build_playback_context,
    compute_story_end_ms,
    resolve_continuous_preroll_start_ms,
    resolve_playback_cursor_target,
)
from backend.engine.scene_bus_render_service import compute_stem_pan_weights, process_voice_unit_signal
from backend.models.project import DialogueLine, ProjectModel, StemLayer, WordToken


class PlaybackStoryMixin:
    """Reproduz o áudio da história nos modos `LINE_ONLY` (isolado) e `CONTINUOUS` (streaming/cache)."""

    def _slice_track_for_cursor(
        self, line: DialogueLine, track: Any, t_sig: np.ndarray,
        sel_start_idx: Optional[int], sel_end_idx: Optional[int],
        rel_word_ms: int, duration_ms: Optional[int],
    ) -> Tuple[np.ndarray, int]:
        offset_ms = getattr(track, "time_offset_ms", getattr(track, "offset_ms", 0))
        if sel_start_idx is None:
            return t_sig, max(0, int(self.sr * (offset_ms / 1000.0)))
        tw_list = getattr(track, "words", None) or []
        if len(tw_list) == len(line.words):
            t_base = line.start_ms + int(offset_ms or 0)
            if tw_list[0].start_ms < t_base or (tw_list[0].start_ms - t_base) > 1200:
                first_rel_ref = max(0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80))
                t_base = tw_list[0].start_ms - first_rel_ref
            trk_rel_s_ms = 0 if sel_start_idx == 0 else max(0, tw_list[sel_start_idx].start_ms - t_base)
            trk_s_samp = min(t_sig.shape[0], max(0, int(self.sr * (trk_rel_s_ms / 1000.0))))
            if sel_end_idx is not None:
                trk_rel_e_ms = max(trk_rel_s_ms + 40, tw_list[sel_end_idx].end_ms - t_base)
                trk_e_samp = min(t_sig.shape[0], max(trk_s_samp + 1, int(self.sr * (trk_rel_e_ms / 1000.0))))
                return t_sig[trk_s_samp:trk_e_samp], 0
            return t_sig[trk_s_samp:], 0
        trk_s_samp = min(t_sig.shape[0], max(0, int(self.sr * (rel_word_ms / 1000.0))))
        if duration_ms is not None and duration_ms > 0:
            return t_sig[trk_s_samp : min(t_sig.shape[0], trk_s_samp + int(self.sr * (duration_ms / 1000.0)))], 0
        return t_sig[trk_s_samp:], 0

    def _compose_line_only_voice_buffer(
        self, project: ProjectModel, line: DialogueLine, word: Optional[WordToken],
        rel_word_ms: int, abs_start_ms: int, duration_ms: Optional[int],
    ) -> Tuple[Optional[np.ndarray], bool]:
        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE"):
            active_tk = line.get_active_track() if hasattr(line, "get_active_track") else None
            tracks_to_render = [active_tk] if active_tk is not None else []
        else:
            tracks_to_render = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []

        v_composite: Optional[np.ndarray] = None
        already_sliced_per_track = False
        if tracks_to_render:
            sel_start_idx = sel_end_idx = None
            if len(tracks_to_render) > 1 and line.words and (rel_word_ms > 0 or (duration_ms is not None and duration_ms > 0)):
                if word is not None:
                    sel_start_idx = next((idx for idx, lw in enumerate(line.words) if lw.id == word.id), None)
                if sel_start_idx is None:
                    sel_start_idx = 0 if rel_word_ms == 0 else min(range(len(line.words)), key=lambda idx: abs(line.words[idx].start_ms - abs_start_ms))
                if duration_ms is not None and duration_ms > 0 and sel_start_idx is not None:
                    sel_end_idx = min(range(sel_start_idx, len(line.words)), key=lambda idx: abs(line.words[idx].end_ms - (abs_start_ms + duration_ms)))
                already_sliced_per_track = sel_start_idx is not None

            max_track_samples = 0
            track_buffers: List[Tuple[np.ndarray, int]] = []
            for trk_idx, track in enumerate(tracks_to_render):
                res_t = process_voice_unit_signal(self, project, line, track, trk_idx, len(tracks_to_render), apply_hygiene=False)
                if res_t is None:
                    continue
                t_sig, offset_samp = self._slice_track_for_cursor(
                    line, track, res_t[0], sel_start_idx if already_sliced_per_track else None, sel_end_idx, rel_word_ms, duration_ms
                )
                max_track_samples = max(max_track_samples, offset_samp + t_sig.shape[0])
                track_buffers.append((t_sig, offset_samp))
            if max_track_samples > 0:
                v_composite = np.zeros((max_track_samples, 2), dtype=np.float32)
                for t_sig, offset_samp in track_buffers:
                    n_c = min(max_track_samples - offset_samp, t_sig.shape[0])
                    if n_c > 0:
                        v_composite[offset_samp : offset_samp + n_c] += t_sig[:n_c]
                v_composite = np.clip(np.nan_to_num(v_composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        elif line.audio_path:
            res_v = process_voice_unit_signal(self, project, line, None, 0, 1, apply_hygiene=False)
            if res_v is not None:
                v_composite = res_v[0]
        return v_composite, already_sliced_per_track

    def _compute_line_lead_samples(self, project: ProjectModel, line: DialogueLine, abs_start_ms: int, rel_word_ms: int, duration_ms: Optional[int]) -> int:
        if not (rel_word_ms == 0 and duration_ms is None and line.words):
            return 0
        first_wid, min_sfx_start_ms = line.words[0].id, abs_start_ms
        for act in project.acts:
            for sc in act.scenes:
                if any(ln.id == line.id for ln in sc.lines):
                    for evt in getattr(sc, "scene_events", []) or []:
                        if (
                            not getattr(evt, "muted", False) and evt.layer == StemLayer.SFX
                            and int(getattr(evt, "offset_ms", 0) or 0) == 0 and int(getattr(evt, "sync_point_ms", 0) or 0) > 0
                            and evt.anchor_word_id == first_wid
                        ):
                            min_sfx_start_ms = min(min_sfx_start_ms, self.resolve_event_timeline_window(project, evt)[0])
                    break
        lead_ms = min(1500, max(0, abs_start_ms - min_sfx_start_ms))
        return int(self.sr * (lead_ms / 1000.0)) if lead_ms > 0 else 0

    def _play_line_only_cursor(
        self, project: ProjectModel, line: DialogueLine, word: Optional[WordToken],
        rel_word_ms: int, abs_start_ms: int, duration_ms: Optional[int],
        loop: bool, preserve_pos_samples: Optional[int],
    ) -> Dict[str, Any]:
        v_composite, already_sliced_per_track = self._compose_line_only_voice_buffer(
            project, line, word, rel_word_ms, abs_start_ms, duration_ms
        )
        no_voice = v_composite is None or v_composite.shape[0] == 0
        if not no_voice:
            v_sig = v_composite
            any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
            voice_silenced_by_solo = False
            if StemLayer.VOICES in project.stems:
                v_bus_cfg = project.stems[StemLayer.VOICES]
                if v_bus_cfg.fx_chain:
                    v_sig, _ = self.vst_host.process_chain_with_auto_gain(v_sig, v_bus_cfg.fx_chain)
                if v_bus_cfg.muted:
                    v_sig = np.zeros_like(v_sig)
                elif v_bus_cfg.gain_db != 0.0 or v_bus_cfg.pan != 0.0:
                    v_sig = v_sig * compute_stem_pan_weights(v_bus_cfg.gain_db, v_bus_cfg.pan)
                voice_silenced_by_solo = any_solo and not bool(getattr(v_bus_cfg, "solo", False))
            if already_sliced_per_track:
                v_slice = v_sig
            else:
                rel_s = min(v_sig.shape[0], max(0, int(self.sr * (rel_word_ms / 1000.0))))
                v_slice = v_sig[rel_s : min(v_sig.shape[0], rel_s + int(self.sr * (duration_ms / 1000.0)))] if (duration_ms is not None and duration_ms > 0) else v_sig[rel_s:]

            lead_samples = self._compute_line_lead_samples(project, line, abs_start_ms, rel_word_ms, duration_ms)
            bg_start_ms = abs_start_ms - int(round((lead_samples / float(self.sr)) * 1000.0)) if lead_samples > 0 else abs_start_ms
            v_for_bg = np.vstack([np.zeros((lead_samples, 2), dtype=np.float32), v_slice]) if lead_samples > 0 else v_slice
            bg_slice = self._render_bg_slice_for_window(project, bg_start_ms, v_for_bg)
            if voice_silenced_by_solo:
                v_slice = np.zeros_like(v_slice)
            v_padded = np.vstack([np.zeros((lead_samples, 2), dtype=np.float32), v_slice]) if lead_samples > 0 else v_slice
            play_buf = self._apply_project_master_stage(project, v_padded + bg_slice, realtime=True)
            has_bg_audio = True
        else:
            end_ms_target = min(line.end_ms, abs_start_ms + int(duration_ms)) if (duration_ms is not None and duration_ms > 0) else line.end_ms
            play_buf = self._render_fast_window(project, abs_start_ms, max(100, end_ms_target - abs_start_ms), realtime_master=True, apply_end_fade=True)
            has_bg_audio = bool(play_buf.shape[0] > 0 and float(np.max(np.abs(play_buf))) > 1e-6)

        played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
        effective_start_ms = bg_start_ms if (not no_voice and lead_samples > 0) else abs_start_ms
        if play_buf.shape[0] > 0:
            self._pb_context = build_playback_context(effective_start_ms, duration_ms, "LINE_ONLY", line, word, loop)
            self._route_and_play_playback_buffer(
                play_buf=play_buf, project=project, abs_start_ms=effective_start_ms,
                played_duration_ms=played_duration_ms, line=line, rel_word_ms=rel_word_ms,
                is_line_only=True, loop=loop, preserve_pos_samples=preserve_pos_samples,
            )
        unvoiced_msg = f"Fala de {line.speaker} ainda sem áudio gerado. Pressione G para sintetizar a voz." if no_voice else ""
        return {
            "ok": True, "is_playing": True, "no_audio_generated": bool(no_voice), "has_background_audio": bool(has_bg_audio),
            "unvoiced_spoken": unvoiced_msg, "mode": "LINE_ONLY", "line_id": line.id,
            "word_id": word.id if word else None, "word_text": word.text if word else "",
            "cursor_ms": abs_start_ms, "line_end_ms": line.start_ms + rel_word_ms + played_duration_ms,
            "played_duration_ms": played_duration_ms, "loop": bool(loop),
            "spoken": (f"Reproduzindo fala de {line.speaker} a partir de '{word.text}'." if word else f"Reproduzindo fala de {line.speaker}."),
        }

    def _start_streamed_or_cached_playback(
        self, project: ProjectModel, line: Optional[DialogueLine], word: Optional[WordToken],
        abs_start_ms: int, duration_ms: Optional[int], loop: bool, preserve_pos_samples: Optional[int],
    ) -> Dict[str, Any]:
        story_end_ms = compute_story_end_ms(project)
        if not self._mix_dirty and self._cached_mix_master is not None and self._cached_mix_project_id == getattr(project, "id", None):
            master = self._cached_mix_master
            s_samp = min(master.shape[0], max(0, int(self.sr * (abs_start_ms / 1000.0))))
            story_end_samp = min(master.shape[0], int(self.sr * (story_end_ms / 1000.0)))
            e_samp = min(master.shape[0], s_samp + int(self.sr * (duration_ms / 1000.0))) if (duration_ms is not None and duration_ms > 0) else max(s_samp, story_end_samp)
            play_buf = master[s_samp:e_samp]
        elif duration_ms is not None and duration_ms > 0:
            play_buf = self._render_fast_window(project, abs_start_ms, int(duration_ms), realtime_master=True, apply_end_fade=True)
        else:
            return self._streamer.start_continuous(
                engine=self, project=project, abs_start_ms=abs_start_ms,
                end_ms=max(abs_start_ms + 50, story_end_ms), line=line, word=word,
                loop=bool(loop), preserve_pos_samples=preserve_pos_samples,
            )

        played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
        if play_buf.shape[0] > 0:
            self._pb_context = build_playback_context(abs_start_ms, duration_ms, "CONTINUOUS", line, word, loop)
            self._route_and_play_playback_buffer(
                play_buf=play_buf, project=project, abs_start_ms=abs_start_ms,
                played_duration_ms=played_duration_ms, line=line, rel_word_ms=0,
                is_line_only=False, loop=loop, preserve_pos_samples=preserve_pos_samples,
            )
        return build_continuous_playback_response(line, word, abs_start_ms, played_duration_ms, loop)

    def play_story_from_cursor(
        self, project: ProjectModel, cursor_ms: Optional[int] = None, duration_ms: Optional[int] = None,
        mode: str = "LINE_ONLY", line_id: Optional[str] = None, word_id: Optional[str] = None,
        loop: bool = False, preserve_pos_samples: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Reproduz o áudio considerando o token selecionado nos modos isolado ou contínuo."""
        self._sync_line_durations_and_prevent_overlap(project)
        line, word, rel_word_ms, abs_start_ms = resolve_playback_cursor_target(project, cursor_ms, line_id, word_id)
        project.cursor_ms = abs_start_ms
        if line is not None:
            project.selected_line_id = line.id
        if word is not None:
            project.selected_word_id = word.id
        project.is_playing = True
        if (mode or "LINE_ONLY").upper() == "LINE_ONLY" and line is not None:
            return self._play_line_only_cursor(project, line, word, rel_word_ms, abs_start_ms, duration_ms, loop, preserve_pos_samples)
        abs_start_ms = resolve_continuous_preroll_start_ms(
            project, line, rel_word_ms, abs_start_ms, cursor_ms, duration_ms, self.resolve_event_timeline_window
        )
        return self._start_streamed_or_cached_playback(project, line, word, abs_start_ms, duration_ms, loop, preserve_pos_samples)
