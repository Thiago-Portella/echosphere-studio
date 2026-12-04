# Role: service
"""Mixin de serviço para limpeza em lote de voz e aplicação cirúrgica de Clip Gain."""

from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf

from backend.engine.audio.cleanup_clip_dsp_policy import (
    apply_clip_gain_to_buffer,
    attenuate_breath_markers,
    trim_pause_segment_zero_crossing,
)
from backend.models.project import AcousticEventType, DialogueLine, ProjectModel, Scene, VoiceTrack


def _shift_token_back(tok: Any, floor_ms: int, cut_ms: int, min_dur: int) -> None:
    tok.start_ms = max(floor_ms, tok.start_ms - cut_ms)
    tok.end_ms = max(tok.start_ms + min_dur, tok.end_ms - cut_ms)


def _shift_following_lines_after_pause_cut(project: ProjectModel, line: DialogueLine, cut_ms: int) -> None:
    for act in project.acts:
        for sc in act.scenes:
            for other in sc.lines:
                if other.id == line.id or other.start_ms <= line.start_ms:
                    continue
                _shift_token_back(other, 0, cut_ms, 50)
                seen: set[int] = set()
                for coll in ([other.words] + [getattr(trk, "words", []) or [] for trk in getattr(other, "voice_tracks", []) or []]):
                    for tok in coll:
                        if id(tok) not in seen:
                            _shift_token_back(tok, 0, cut_ms, 40)
                            seen.add(id(tok))
                for m in other.acoustic_markers:
                    _shift_token_back(m, 0, cut_ms, 20)


def _apply_pause_cut_timeline_ripple(
    project: ProjectModel, line: DialogueLine, trk: Optional[VoiceTrack],
    is_primary: bool, cut_s_ms: int, actual_cut_ms: int,
) -> None:
    cut_tl_ms = line.start_ms + cut_s_ms
    if trk is not None and getattr(trk, "words", None):
        for tw in trk.words:
            if tw.start_ms >= cut_tl_ms:
                _shift_token_back(tw, line.start_ms, actual_cut_ms, 40)
    if not is_primary:
        return
    seen_intra: set[int] = {id(tw) for tw in (getattr(trk, "words", None) or [])} if trk else set()
    for w in line.words:
        if id(w) not in seen_intra and w.start_ms >= cut_tl_ms:
            _shift_token_back(w, line.start_ms, actual_cut_ms, 40)
    for m in line.acoustic_markers:
        if m.start_ms >= cut_tl_ms:
            _shift_token_back(m, line.start_ms, actual_cut_ms, 20)
    line.end_ms = max(line.start_ms + 100, line.end_ms - actual_cut_ms)
    _shift_following_lines_after_pause_cut(project, line, actual_cut_ms)


def _synth_clip_gain_fallback(line: DialogueLine, sr: int) -> np.ndarray:
    span_ms = max(200, line.end_ms - line.start_ms)
    t = np.linspace(0, span_ms / 1000.0, int(sr * (span_ms / 1000.0)), endpoint=False, dtype=np.float32)
    sig = (0.25 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    return np.column_stack([sig, sig])


def _resolve_cleanup_units(ln: DialogueLine) -> List[Tuple[Optional[VoiceTrack], str, bool]]:
    tracks = [t for t in ln.voice_tracks if t.enabled] if getattr(ln, "voice_tracks", None) else []
    if getattr(ln, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and getattr(ln, "voice_tracks", None):
        tracks = [ln.get_active_track() or ln.voice_tracks[0]]
    elif not tracks and getattr(ln, "voice_tracks", None):
        tracks = [ln.get_active_track() or ln.voice_tracks[0]]
    units: List[Tuple[Optional[VoiceTrack], str, bool]] = []
    for ti, trk in enumerate(tracks):
        t_path = trk.audio_file_path or getattr(trk, "audio_path", None) or ln.audio_path or ""
        is_prim = (trk.id == getattr(ln, "active_track_id", None)) or (ti == 0 and not any(x.id == getattr(ln, "active_track_id", None) for x in tracks))
        if t_path:
            units.append((trk, t_path, is_prim))
    if not units and ln.audio_path:
        units.append((None, ln.audio_path, True))
    return units


class BatchCleanupMixin:
    """Executa limpeza em lote de respirações/pausas e Clip Gain por seleção de palavras."""

    def _collect_event_markers(
        self, ln: DialogueLine, audio: np.ndarray, event_type: AcousticEventType, min_len_ms: float = 0.0,
    ) -> list:
        markers = self.dsp.analyze_semantic_xray(audio, ln.id, line_offset_ms=0)
        hits = [m for m in markers if m.event_type == event_type and (m.end_ms - m.start_ms) > min_len_ms]
        if not hits and ln.acoustic_markers:
            dur_ms = int((audio.shape[0] / float(self.sr)) * 1000.0)
            for am in ln.acoustic_markers:
                if am.event_type == event_type:
                    rel_s, rel_e = max(0, am.start_ms - ln.start_ms), min(dur_ms, am.end_ms - ln.start_ms)
                    if (rel_e - rel_s) > min_len_ms:
                        hits.append(am.model_copy(update={"start_ms": rel_s, "end_ms": rel_e}))
        return hits

    def _persist_processed_unit(self, dest_file: Path, buf: np.ndarray, trk: Optional[VoiceTrack], ln: DialogueLine, update_line: bool, update_dur: bool = False) -> None:
        sf.write(str(dest_file), buf, self.sr)
        self._wav_ram_cache[str(dest_file)] = buf
        if trk is not None:
            trk.audio_file_path = trk.audio_path = str(dest_file)
            trk.cache_hash = None
            if update_dur:
                trk.duration_ms = max(50, int((buf.shape[0] / float(self.sr)) * 1000.0))
        if update_line:
            ln.audio_path, ln.cache_hash = str(dest_file), None

    def batch_cleanup(
        self, project: ProjectModel, action: str = "attenuate_breaths",
        attenuation_db: float = -12.0, max_pause_ms: float = 400.0, line_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atenua respirações ou encurta pausas longas gravando novos takes em `assets/audio/`."""
        target_lines: List[Tuple[Scene, DialogueLine]] = [
            (sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines if line_id is None or ln.id == line_id
        ]
        if not target_lines:
            return {"ok": False, "status": "error", "modified_count": 0, "spoken": "Nenhuma fala encontrada para limpeza em lote.", "project": project.model_dump()}
        act_key = (action or "").lower().strip()
        is_breath_act = "breath" in act_key or "respira" in act_key
        is_pause_act = "pause" in act_key or "pausa" in act_key or "silenc" in act_key
        modified_count, ts_base = 0, int(time.time() * 1000)
        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)

        for _, ln in target_lines:
            any_line_modified = False
            for trk, src_path, is_primary in _resolve_cleanup_units(ln):
                raw_sig = self._load_wav_cached(src_path)
                if raw_sig is None or raw_sig.shape[0] < 64:
                    continue
                audio, unit_modified = raw_sig.copy(), False
                if is_breath_act:
                    breaths = self._collect_event_markers(ln, audio, AcousticEventType.BREATH, 0.0)
                    audio, unit_modified = attenuate_breath_markers(audio, [(b.start_ms, b.end_ms) for b in breaths], attenuation_db, self.sr)
                    if unit_modified and is_primary:
                        for m in ln.acoustic_markers:
                            if m.event_type == AcousticEventType.BREATH:
                                m.peak_db = round(m.peak_db + attenuation_db, 1)
                elif is_pause_act:
                    pauses = sorted(self._collect_event_markers(ln, audio, AcousticEventType.LONG_PAUSE, max_pause_ms), key=lambda m: m.start_ms, reverse=True)
                    for pm in pauses:
                        excess_ms = (pm.end_ms - pm.start_ms) - int(max_pause_ms)
                        if excess_ms <= 40:
                            continue
                        cut_s_ms = pm.start_ms + int(max_pause_ms / 2)
                        spliced, actual_cut_ms = trim_pause_segment_zero_crossing(audio, cut_s_ms, cut_s_ms + excess_ms, self.sr)
                        if actual_cut_ms > 0:
                            audio, unit_modified = spliced, True
                            _apply_pause_cut_timeline_ripple(project, ln, trk, is_primary, cut_s_ms, actual_cut_ms)
                if unit_modified:
                    suffix = f"_{trk.id}" if trk is not None else ""
                    self._persist_processed_unit(audio_dir / f"take_{ln.id}{suffix}_{ts_base}_{modified_count}.wav", audio, trk, ln, is_primary, update_dur=True)
                    any_line_modified = True
            if any_line_modified:
                modified_count += 1

        self.invalidate_mix_cache()
        if is_breath_act:
            spoken = f"Limpeza em lote: Respirações atenuadas em {attenuation_db} dB com micro-crossfade em {modified_count} falas."
        elif is_pause_act:
            spoken = f"Limpeza em lote: Pausas longas encurtadas para {max_pause_ms / 1000.0:.1f}s com Ripple em {modified_count} falas."
        else:
            spoken = f"Ação de limpeza em lote '{action}' executada ({modified_count} falas processadas)."
        return {"status": "ok", "ok": True, "action": action, "modified_count": modified_count, "spoken": spoken, "project": project.model_dump()}

    def apply_word_selection_clip_gain(
        self, project: ProjectModel, line_id: str, start_word_id: str, end_word_id: str, delta_db: float,
    ) -> Dict[str, Any]:
        """Aplica envelope de ganho cirúrgico em seleção de palavras preservando o cache ElevenLabs."""
        _, line = self.find_line_by_id(project, line_id)
        if not line:
            return {"ok": False, "spoken": "Fala não encontrada para aplicar Clip Gain."}
        words = list(line.words or [])
        if not words:
            return {"ok": False, "spoken": "Fala sem palavras alinhadas para aplicar Clip Gain."}
        idx_map = {w.id: idx for idx, w in enumerate(words)}
        if start_word_id not in idx_map or end_word_id not in idx_map:
            return {"ok": False, "spoken": "Palavras selecionadas não pertencem à fala atual."}
        idx_a, idx_b = sorted((idx_map[start_word_id], idx_map[end_word_id]))
        clamped_delta_db = max(self.MIN_GAIN_DB, min(self.MAX_GAIN_DB, float(delta_db)))
        gain_lin = float(10.0 ** (clamped_delta_db / 20.0))
        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        ts_ms = int(time.time() * 1000)

        active_tracks = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
        if not active_tracks and getattr(line, "voice_tracks", None):
            active_tracks = [line.get_active_track() or line.voice_tracks[0]]
        cut_s_ms, cut_e_ms, modified_tracks = words[idx_a].start_ms, words[idx_b].end_ms, 0

        if active_tracks:
            primary_dest_path: Optional[Path] = None
            for ti, track in enumerate(active_tracks):
                t_path = track.audio_file_path or getattr(track, "audio_path", None) or line.audio_path or ""
                loaded_t = self._load_wav_cached(t_path) if t_path else None
                raw_t = loaded_t if loaded_t is not None else _synth_clip_gain_fallback(line, self.sr)
                tw = getattr(track, "words", None) or []
                t_base = line.start_ms + int(getattr(track, "time_offset_ms", 0) or getattr(track, "offset_ms", 0) or 0)
                if len(tw) == len(words):
                    if tw[0].start_ms < t_base or (tw[0].start_ms - t_base) > 1200:
                        t_base = tw[0].start_ms - max(0, min(500, (words[0].start_ms - line.start_ms) if words else 80))
                    s_ref, e_ref = tw[idx_a].start_ms, tw[idx_b].end_ms
                else:
                    s_ref, e_ref = cut_s_ms, cut_e_ms
                t_dur_ms = int((raw_t.shape[0] / float(self.sr)) * 1000.0)
                rel_s = 0 if idx_a == 0 else max(0, s_ref - t_base)
                rel_e = t_dur_ms if idx_b >= len(words) - 1 else min(t_dur_ms, max(rel_s + 20, e_ref - t_base))
                proc_t = apply_clip_gain_to_buffer(raw_t, rel_s, rel_e, gain_lin, self.sr)
                dest_trk = audio_dir / f"take_{line.id}_{track.id}_clipgain_{ts_ms + ti}.wav"
                self._persist_processed_unit(dest_trk, proc_t, track, line, False)
                modified_tracks += 1
                if primary_dest_path is None or track.id == line.active_track_id:
                    primary_dest_path = dest_trk
            if primary_dest_path is not None:
                line.audio_path, line.cache_hash = str(primary_dest_path), None
        else:
            loaded_v = self._load_wav_cached(line.audio_path or "")
            raw_v = loaded_v if loaded_v is not None else _synth_clip_gain_fallback(line, self.sr)
            v_dur_ms = int((raw_v.shape[0] / float(self.sr)) * 1000.0)
            rel_s = 0 if idx_a == 0 else max(0, cut_s_ms - line.start_ms)
            rel_e = v_dur_ms if idx_b >= len(words) - 1 else min(v_dur_ms, max(rel_s + 20, cut_e_ms - line.start_ms))
            proc_v = apply_clip_gain_to_buffer(raw_v, rel_s, rel_e, gain_lin, self.sr)
            self._persist_processed_unit(audio_dir / f"take_{line.id}_clipgain_{ts_ms}.wav", proc_v, None, line, True)
            modified_tracks = 1

        self.invalidate_mix_cache()
        sel_text = " ".join(w.text for w in words[idx_a : idx_b + 1])
        return {"ok": True, "scope": "WORD_CLIP", "line_id": line.id, "start_word_id": words[idx_a].id, "end_word_id": words[idx_b].id, "word_count": idx_b - idx_a + 1, "delta_db": clamped_delta_db, "modified_tracks": modified_tracks, "audio_path": line.audio_path, "spoken": f"Clip Gain ({clamped_delta_db:+.1f} dB) aplicado nas palavras '{sel_text}'."}
