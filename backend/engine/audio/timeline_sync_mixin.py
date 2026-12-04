# Role: service
"""Mixin de serviço para sincronização temporal, ripple entre falas e janelas de eventos."""

from typing import List, Optional, Tuple

from backend.engine.audio.timeline_ripple_policy import (
    adjust_explicit_custom_gap_on_ripple as _adjust_gap_policy,
    build_words_preserving_anchors as _build_words_preserving_anchors_policy,
    is_first_global_line as _is_first_global_line_policy,
    resolve_event_raw_start_ms as _resolve_event_raw_start_ms_policy,
    resolve_event_timeline_window as _resolve_event_timeline_window_policy,
    ripple_subsequent_lines as _ripple_subsequent_lines_policy,
    shift_line_and_following_by_ms as _shift_line_policy,
)
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, WordToken


def _shift_tokens_by_delta(line: DialogueLine, shift_ms: int) -> None:
    seen: set[int] = set()
    for w in line.words:
        if id(w) not in seen:
            w.start_ms, w.end_ms = max(0, w.start_ms + shift_ms), max(max(0, w.start_ms + shift_ms) + 40, w.end_ms + shift_ms)
            seen.add(id(w))
    for trk in getattr(line, "voice_tracks", []) or []:
        for coll in (getattr(trk, "words", []) or [], getattr(trk, "unaligned_words", []) or []):
            for tw in coll:
                if id(tw) not in seen:
                    tw.start_ms = max(0, tw.start_ms + shift_ms)
                    tw.end_ms = max(tw.start_ms + 40, tw.end_ms + shift_ms)
                    seen.add(id(tw))
    for m in line.acoustic_markers:
        m.start_ms = max(0, m.start_ms + shift_ms)
        m.end_ms = max(m.start_ms + 20, m.end_ms + shift_ms)


def _compute_line_preroll_reqs(scene_events: list, line: DialogueLine, line_idx: int) -> Tuple[int, int]:
    word_rel = {w.id: max(0, int(w.start_ms) - int(line.start_ms)) for w in line.words}
    needed_first_ms = max_preroll_ms = 0
    for ev in scene_events:
        if getattr(ev, "muted", False):
            continue
        off = int(getattr(ev, "offset_ms", 0) or 0)
        if off >= 0 or not ((ev.anchor_word_id in word_rel) or (ev.anchor_word_id is None and line_idx == 0)):
            continue
        pre_ms = abs(off)
        needed_first_ms = max(needed_first_ms, max(0, pre_ms - word_rel.get(ev.anchor_word_id, 0)))
        if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP":
            max_preroll_ms = max(max_preroll_ms, pre_ms)
    return needed_first_ms, max_preroll_ms


def _compute_line_shift_ms(
    line: DialogueLine, is_first_global: bool, prev_end_ms: int,
    needed_first_ms: int, max_preroll_ms: int,
) -> int:
    has_explicit = getattr(line, "timing_explicitly_set", False) and getattr(line, "custom_gap_ms", None) is not None
    if is_first_global:
        if has_explicit:
            return max(0, int(line.custom_gap_ms or 0), needed_first_ms) - line.start_ms
        if needed_first_ms > 0 and line.start_ms < needed_first_ms:
            return needed_first_ms - line.start_ms
        return 0
    if has_explicit:
        base_target = max(0, prev_end_ms + int(line.custom_gap_ms or 0))
        target_start = max(base_target, prev_end_ms + max_preroll_ms) if max_preroll_ms > 0 else base_target
        return target_start - line.start_ms
    min_gap, target_gap = max(250, max_preroll_ms), max(300, max_preroll_ms)
    if prev_end_ms > 0 and line.start_ms < prev_end_ms + min_gap:
        return (prev_end_ms + target_gap) - line.start_ms
    return 0


class TimelineSyncMixin:
    """Sincroniza duração real de takes WAV, previne sobreposição e propaga ripple na história."""

    def _shift_line_and_following_by_ms(self, project: ProjectModel, target_line_id: str, delta_ms: int) -> None:
        _shift_line_policy(project, target_line_id, delta_ms)

    def _is_first_global_line(self, project: ProjectModel, line_id: str) -> bool:
        return _is_first_global_line_policy(project, line_id)

    def _adjust_explicit_custom_gap_on_ripple(self, project: ProjectModel, line: Optional[DialogueLine], net_delta_ms: int) -> None:
        _adjust_gap_policy(project, line, net_delta_ms)

    def _sync_line_durations_and_prevent_overlap(self, project: ProjectModel) -> None:
        """Sincroniza `[start_ms, end_ms]` com a duração real do WAV e evita atropelo entre falas."""
        prev_end_ms, is_first_global = 0, True
        for act in project.acts:
            for scene in act.scenes:
                scene_events = getattr(scene, "scene_events", []) or []
                for l_idx, line in enumerate(scene.lines):
                    needed_first_ms, max_preroll_ms = _compute_line_preroll_reqs(scene_events, line, l_idx)
                    shift_ms = _compute_line_shift_ms(line, is_first_global, prev_end_ms, needed_first_ms, max_preroll_ms)
                    if shift_ms != 0:
                        line.start_ms = max(0, line.start_ms + shift_ms)
                        line.end_ms = max(line.start_ms + 200, line.end_ms + shift_ms)
                        _shift_tokens_by_delta(line, shift_ms)

                    is_first_global = False
                    max_track_samples = self._get_wav_duration_samples(line.audio_path or "")
                    for trk in getattr(line, "voice_tracks", []) or []:
                        if trk.enabled:
                            trk_path = trk.audio_file_path or getattr(trk, "audio_path", None) or ""
                            max_track_samples = max(max_track_samples, self._get_wav_duration_samples(trk_path))
                        for w_coll in (getattr(trk, "words", None) or [], getattr(trk, "unaligned_words", None) or []):
                            if w_coll:
                                t_base = line.start_ms + int(getattr(trk, "time_offset_ms", 0) or 0)
                                first_rel_ref = max(0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80))
                                if w_coll[0].start_ms < t_base or (w_coll[0].start_ms - t_base) > 1200:
                                    fix_shift = (t_base + first_rel_ref) - w_coll[0].start_ms
                                    for tw in w_coll:
                                        tw.start_ms = max(t_base, tw.start_ms + fix_shift)
                                        tw.end_ms = max(tw.start_ms + 40, tw.end_ms + fix_shift)
                    if max_track_samples > 0:
                        real_dur_ms = max(200, int((max_track_samples / float(self.sr)) * 1000.0))
                        line.end_ms = line.start_ms + real_dur_ms
                        if line.words:
                            max_w_end, min_w_start = max(w.end_ms for w in line.words), min(w.start_ms for w in line.words)
                            if min_w_start >= line.start_ms and max_w_end <= line.end_ms + 300:
                                for w in line.words:
                                    w.start_ms = min(line.end_ms - 40, max(line.start_ms, w.start_ms))
                                    w.end_ms = min(line.end_ms, max(w.start_ms + 40, w.end_ms))
                            elif max_w_end > line.end_ms or min_w_start < line.start_ms:
                                old_span, usable_dur = max(100, max_w_end - min_w_start), max(150, real_dur_ms - 80)
                                for w in line.words:
                                    rel_s = max(0, w.start_ms - min_w_start)
                                    rel_e = max(rel_s + 50, w.end_ms - min_w_start)
                                    new_s = line.start_ms + int((rel_s / float(old_span)) * usable_dur)
                                    new_e = line.start_ms + int((rel_e / float(old_span)) * usable_dur)
                                    w.start_ms = min(line.end_ms - 40, max(line.start_ms, new_s))
                                    w.end_ms = min(line.end_ms, max(w.start_ms + 40, new_e))
                    prev_end_ms = line.end_ms

    def _build_words_preserving_anchors(
        self, project: ProjectModel, line: DialogueLine, aligned_words: List[WordToken], line_start_ms: int,
    ) -> List[WordToken]:
        return _build_words_preserving_anchors_policy(project, line, aligned_words, line_start_ms)

    def _ripple_subsequent_lines(self, project: ProjectModel, changed_line_id: str, delta_ms: int) -> None:
        _ripple_subsequent_lines_policy(project, changed_line_id, delta_ms)

    def _resolve_event_raw_start_ms(self, project: ProjectModel, event: AnchoredEvent) -> Tuple[Optional[Scene], int]:
        return _resolve_event_raw_start_ms_policy(project, event)

    def resolve_event_timeline_window(self, project: ProjectModel, event: AnchoredEvent) -> Tuple[int, int]:
        return _resolve_event_timeline_window_policy(project, event)
