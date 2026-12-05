# Role: service
"""Mixin de serviço para corte destrutivo de palavras ou trechos com Zero-Crossing e Ripple."""

import logging
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf

from backend.engine.audio.timeline_ripple_policy import update_tokens_for_cut
from backend.engine.audio.waveform_splice_policy import splice_word_cut_waveform, synth_fallback_tone
from backend.models.project import DialogueLine, ProjectModel, Scene, WordToken

_LOGGER = logging.getLogger(__name__)


def _resolve_cut_target(
    engine: Any, project: ProjectModel, word_id: Optional[str],
) -> Tuple[Optional[List[Tuple[Optional[Scene], DialogueLine]]], int, int, Optional[WordToken], bool, str, str]:
    sel_s, sel_e = getattr(project, "selection_start_ms", None), getattr(project, "selection_end_ms", None)
    if sel_s is not None and sel_e is not None and sel_e > sel_s:
        cut_s, cut_e = int(sel_s), int(sel_e)
        hits = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines if not (ln.end_ms <= cut_s or ln.start_ms >= cut_e)]
        if not hits:
            sc_l, ln_l = engine.find_line_by_id(project, project.selected_line_id)
            if ln_l:
                hits = [(sc_l, ln_l)]
        if not hits:
            return None, 0, 0, None, True, "", "Nenhuma fala encontrada para corte."
        return hits, cut_s, cut_e, None, True, f"intervalo de {cut_s}ms a {cut_e}ms", ""

    sc, ln, word = engine.find_word_by_id(project, word_id or project.selected_word_id)
    if not ln or not word:
        return None, 0, 0, None, False, "", "Nenhuma palavra ou seleção válida para corte."
    return [(sc, ln)], word.start_ms, word.end_ms, word, False, word.text, ""


def _fallback_line_tone(ln_obj: DialogueLine, sr: int) -> np.ndarray:
    return synth_fallback_tone(sr, dur_sec=max(200, ln_obj.end_ms - ln_obj.start_ms) / 1000.0, freq_hz=220.0, amp=0.3)


def _propagate_ripple_and_anchors(
    project: ProjectModel, intersecting: List[Tuple[Optional[Scene], DialogueLine]],
    touched_scenes: List[Tuple[Scene, int]], deleted_ids: set[str],
    word_scene: Dict[str, str], cut_s_ms: int, cut_e_ms: int, ripple_ms: int,
) -> None:
    if deleted_ids:
        surv_by_sc: Dict[str, List[WordToken]] = {}
        for sc_s, ln_s in intersecting:
            if sc_s is not None: surv_by_sc.setdefault(sc_s.id, []).extend(w for w in ln_s.words if w.id not in deleted_ids)
        ref_by_sc = {sc_ev.id: ref_s_ms for sc_ev, ref_s_ms in touched_scenes}
        def _pick(wid: str, fb_sc: str, ref_ms: int, use_end: bool = False) -> Optional[str]:
            o_surv = surv_by_sc.get(word_scene.get(wid, fb_sc), [])
            return min(o_surv, key=lambda sw: abs((sw.end_ms if use_end else sw.start_ms) - ref_ms)).id if o_surv else None
        for act in project.acts:
            for sc in act.scenes:
                for ev in list(getattr(sc, "events", None) or []) + list(getattr(sc, "scene_events", None) or []):
                    if ev.anchor_word_id in deleted_ids:
                        ev.anchor_word_id = _pick(ev.anchor_word_id, sc.id, ref_by_sc.get(word_scene.get(ev.anchor_word_id, sc.id), cut_s_ms))
                    if getattr(ev, "end_anchor_word_id", None) in deleted_ids:
                        ev.end_anchor_word_id = _pick(ev.end_anchor_word_id, sc.id, cut_e_ms, use_end=True)
                        if ev.end_anchor_word_id is None: ev.end_line_id = None
                    for kf in (getattr(ev, "automation_keyframes", None) or []):
                        if getattr(kf, "anchor_word_id", None) in deleted_ids: kf.anchor_word_id = _pick(kf.anchor_word_id, sc.id, cut_s_ms)

    touched_ids = {ln.id for _, ln in intersecting}
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.id in touched_ids: continue
                if ln.start_ms > cut_s_ms: ln.start_ms = max(0, ln.start_ms - ripple_ms)
                if ln.end_ms > cut_s_ms: ln.end_ms = max(ln.start_ms + 50, ln.end_ms - ripple_ms)
                seen: set[int] = set()
                for coll in ([ln.words] + [getattr(trk, "words", []) or [] for trk in getattr(ln, "voice_tracks", []) or []]):
                    for tok in coll:
                        if id(tok) not in seen and tok.start_ms > cut_s_ms:
                            tok.start_ms = max(0, tok.start_ms - ripple_ms); tok.end_ms = max(tok.start_ms + 40, tok.end_ms - ripple_ms); seen.add(id(tok))


class WordCutMixin:
    """Executa cortes cirúrgicos de palavra ou seleção com proteção ao cache ElevenLabs."""

    def _update_tokens_for_cut(
        self, words: List[WordToken], cut_s_ms: int, cut_e_ms: int, cut_dur_ms: int,
        line_start_ms: int, line_end_ms: int, shift_before_ms: int = 0, is_sel: bool = True,
        target_wid: Optional[str] = None, deleted_ids: Optional[set] = None, clone_ids: Optional[set[int]] = None,
    ) -> List[WordToken]:
        return update_tokens_for_cut(
            words, cut_s_ms, cut_e_ms, cut_dur_ms, line_start_ms, line_end_ms,
            shift_before_ms, is_sel, target_wid, deleted_ids, clone_ids,
        )

    def _write_cut_take(self, dest_path: Any, buf: np.ndarray, written_paths: Optional[List[Any]] = None) -> None:
        sf.write(str(dest_path), buf, self.sr)
        self._wav_ram_cache[str(dest_path)] = buf
        if written_paths is not None:
            written_paths.append(dest_path)

    def _cleanup_staged_takes(self, written_paths: List[Any]) -> None:
        for p in written_paths:
            self._wav_ram_cache.pop(str(p), None)
            try:
                p.unlink(missing_ok=True)
            except OSError as exc:
                _LOGGER.warning("Falha ao remover take temporário órfão %s: %s", p, exc)

    def _prepare_active_tracks_cut(
        self, ln_i: DialogueLine, active_tracks: list, audio_dir: Any, ts_ms: int, ln_idx: int,
        orig_s_ms: int, orig_e_ms: int, local_s_ms: int, local_e_ms: int, shift_before: int,
        is_sel: bool, word: Optional[WordToken], word_idx: Optional[int], line_word_ids: set[int],
        written_paths: Optional[List[Any]] = None,
    ) -> Tuple[int, List[Tuple[Any, Optional[str], Optional[int], Optional[List[WordToken]]]], str, int, int]:
        prim_path, prim_orig_d, prim_new_d = None, max(50, orig_e_ms - orig_s_ms), 50
        pending_tracks: List[Tuple[Any, Optional[str], Optional[int], Optional[List[WordToken]]]] = []
        new_ln_s = max(0, orig_s_ms - shift_before)
        for ti, trk in enumerate(active_tracks):
            t_path = trk.audio_file_path or getattr(trk, "audio_path", None)
            raw_t = (self._load_wav_cached(t_path) if t_path else None)
            if raw_t is None:
                raw_t = _fallback_line_tone(ln_i, self.sr)
            t_dur_ms = int((raw_t.shape[0] / float(self.sr)) * 1000.0)
            t_off_ms = getattr(trk, "time_offset_ms", 0) or getattr(trk, "offset_ms", 0) or 0
            tw_list = getattr(trk, "words", None) or []
            clone_all_ids = line_word_ids | {id(tw) for tw in tw_list}
            t_s, t_e, t_wid = local_s_ms, local_e_ms, (word.id if (word and ln_idx == 0) else None)
            if not is_sel and word_idx is not None and len(tw_list) == len(ln_i.words):
                t_s, t_e, t_wid = tw_list[word_idx].start_ms, tw_list[word_idx].end_ms, tw_list[word_idx].id
            rel_s_ms = max(0, t_s - (orig_s_ms + t_off_ms))
            if rel_s_ms >= t_dur_ms:
                orig_d = new_d = max(50, t_dur_ms)
                new_words = update_tokens_for_cut(tw_list, t_s, t_e, 0, new_ln_s, new_ln_s + new_d, shift_before, is_sel, t_wid, clone_ids=clone_all_ids) if (shift_before > 0 and tw_list) else None
                pending_tracks.append((trk, None, None, new_words))
                eff_path = trk.audio_file_path
            else:
                rel_e_ms = min(t_dur_ms, max(rel_s_ms + 10, t_e - (orig_s_ms + t_off_ms)))
                spliced_t, orig_d, new_d = splice_word_cut_waveform(raw_t, int(self.sr * (rel_s_ms / 1000.0)), int(self.sr * (rel_e_ms / 1000.0)), self.sr, crossfade_ms=5.0)
                dest_trk = audio_dir / f"take_{ln_i.id}_{trk.id}_{ts_ms + ln_idx * 10 + ti}.wav"
                self._write_cut_take(dest_trk, spliced_t, written_paths)
                new_words = update_tokens_for_cut(tw_list, t_s, t_e, max(0, orig_d - new_d), new_ln_s, new_ln_s + new_d, shift_before, is_sel, t_wid, clone_ids=clone_all_ids) if tw_list else None
                eff_path = str(dest_trk)
                pending_tracks.append((trk, eff_path, new_d, new_words))
            if trk.id == ln_i.active_track_id or (prim_path is None and trk == active_tracks[0]):
                prim_path, prim_orig_d, prim_new_d = eff_path, orig_d, new_d
        return (max(20, prim_orig_d - prim_new_d) if (prim_orig_d - prim_new_d) > 0 else 0), pending_tracks, str(prim_path), new_ln_s, new_ln_s + prim_new_d

    def _apply_pending_tracks(self, ln_i: DialogueLine, pending_tracks: list, prim_path: str, new_s: int, new_e: int) -> None:
        for trk, eff_path, trk_dur, new_words in pending_tracks:
            if eff_path is not None:
                trk.audio_file_path, trk.audio_path, trk.cache_hash, trk.duration_ms = eff_path, eff_path, None, trk_dur
            if new_words is not None:
                trk.words = new_words
        ln_i.audio_path, ln_i.cache_hash, ln_i.start_ms, ln_i.end_ms = prim_path, None, new_s, new_e

    def _cut_active_tracks(
        self, ln_i: DialogueLine, active_tracks: list, audio_dir: Any, ts_ms: int, ln_idx: int,
        orig_s_ms: int, orig_e_ms: int, local_s_ms: int, local_e_ms: int, shift_before: int,
        is_sel: bool, word: Optional[WordToken], word_idx: Optional[int], line_word_ids: set[int],
    ) -> int:
        cut_ms, pending_tracks, prim_path, new_s, new_e = self._prepare_active_tracks_cut(
            ln_i, active_tracks, audio_dir, ts_ms, ln_idx, orig_s_ms, orig_e_ms,
            local_s_ms, local_e_ms, shift_before, is_sel, word, word_idx, line_word_ids,
        )
        self._apply_pending_tracks(ln_i, pending_tracks, prim_path, new_s, new_e)
        return cut_ms

    def delete_word_or_selection_with_ripple(self, project: ProjectModel, word_id: Optional[str] = None) -> Dict[str, Any]:
        """Corta palavra ou seleção com Zero-Crossing, micro-crossfade de 5ms e Ripple multi-fala/multi-faixa."""
        intersecting, cut_s_ms, cut_e_ms, word, is_sel, removed_text, err = _resolve_cut_target(self, project, word_id)
        if not intersecting:
            return {"ok": False, "spoken": err}
        _, line = intersecting[0]
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para corte."}

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        ts_ms = int(time.time() * 1000)
        deleted_ids: set[str] = set()
        total_ripple_ms = 0
        touched_scenes: List[Tuple[Scene, int]] = []
        staged_commits: List[Tuple[Any, ...]] = []
        written_paths: List[Any] = []

        # Fase 1: prepara e grava todos os takes em disco antes de mutar qualquer objeto em memória.
        for ln_idx, (sc_i, ln_i) in enumerate(intersecting):
            orig_s_ms, orig_e_ms = int(ln_i.start_ms), int(ln_i.end_ms)
            loc_s = max(orig_s_ms, cut_s_ms)
            loc_e = min(orig_e_ms, cut_e_ms)
            if loc_e <= loc_s:
                loc_s, loc_e = cut_s_ms, cut_e_ms
            shift_b = total_ripple_ms if ln_idx > 0 else 0
            ln_word_ids = {id(lw) for lw in ln_i.words}
            w_idx = next((wi for wi, lw in enumerate(ln_i.words) if word is not None and lw.id == word.id), None)
            tracks = [t for t in ln_i.voice_tracks if t.enabled] if getattr(ln_i, "voice_tracks", None) else []
            if not tracks and getattr(ln_i, "voice_tracks", None):
                tracks = [ln_i.get_active_track() or ln_i.voice_tracks[0]]

            try:
                if tracks:
                    line_cut_ms, pending_tracks, new_audio_path, new_start_ms, new_end_ms = self._prepare_active_tracks_cut(
                        ln_i, tracks, audio_dir, ts_ms, ln_idx, orig_s_ms, orig_e_ms,
                        loc_s, loc_e, shift_b, is_sel, word, w_idx, ln_word_ids, written_paths,
                    )
                else:
                    loaded_v = self._load_wav_cached(ln_i.audio_path) if ln_i.audio_path else None
                    raw_v = loaded_v if loaded_v is not None else _fallback_line_tone(ln_i, self.sr)
                    rel_s = max(0, loc_s - orig_s_ms)
                    rel_e = min(int((raw_v.shape[0] / float(self.sr)) * 1000.0), max(rel_s + 10, loc_e - orig_s_ms))
                    spliced_v, orig_d, new_d = splice_word_cut_waveform(raw_v, int(self.sr * (rel_s / 1000.0)), int(self.sr * (rel_e / 1000.0)), self.sr, crossfade_ms=5.0)
                    dest_p = audio_dir / f"take_{ln_i.id}_{ts_ms + ln_idx}.wav"
                    self._write_cut_take(dest_p, spliced_v, written_paths)
                    pending_tracks, new_audio_path = [], str(dest_p)
                    line_cut_ms = max(20, orig_d - new_d) if (orig_d - new_d) > 0 else 0
                    new_start_ms = max(0, orig_s_ms - shift_b)
                    new_end_ms = new_start_ms + new_d
            except Exception as exc:
                self._cleanup_staged_takes(written_paths)
                return {"ok": False, "error": str(exc), "spoken": f"Falha ao gravar o áudio cortado no disco: {exc}"}

            staged_commits.append((sc_i, ln_i, ln_idx, loc_s, loc_e, shift_b, ln_word_ids, tracks, pending_tracks, new_audio_path, new_start_ms, new_end_ms, line_cut_ms))
            total_ripple_ms += line_cut_ms

        # Fase 2: aplica atomicamente todas as mutações em memória após todas as gravações terem sucesso.
        word_scene: Dict[str, str] = {w.id: sc_i.id for sc_i, ln_i, *_ in staged_commits if sc_i is not None for w in ln_i.words}
        for sc_i, ln_i, ln_idx, loc_s, loc_e, shift_b, ln_word_ids, tracks, pending_tracks, new_audio_path, new_start_ms, new_end_ms, line_cut_ms in staged_commits:
            self._apply_pending_tracks(ln_i, pending_tracks, new_audio_path, new_start_ms, new_end_ms)
            target_w = word.id if (word and ln_idx == 0) else None
            ln_i.words = update_tokens_for_cut(ln_i.words, loc_s, loc_e, line_cut_ms, ln_i.start_ms, ln_i.end_ms, shift_b, is_sel, target_w, deleted_ids)
            ln_i.text = " ".join(w.text for w in ln_i.words)
            for trk in (getattr(ln_i, "voice_tracks", None) or []):
                if trk.words and trk not in tracks:
                    trk.words = update_tokens_for_cut(trk.words, loc_s, loc_e, line_cut_ms, ln_i.start_ms, ln_i.end_ms, shift_b, is_sel, target_w, clone_ids=ln_word_ids)
            if sc_i is not None and not any(s.id == sc_i.id for s, _ in touched_scenes):
                touched_scenes.append((sc_i, loc_s))

        _propagate_ripple_and_anchors(project, intersecting, touched_scenes, deleted_ids, word_scene, cut_s_ms, cut_e_ms, total_ripple_ms)
        project.selection_start_ms = project.selection_end_ms = None
        if line.words:
            project.selected_word_id, project.cursor_ms = line.words[0].id, line.words[0].start_ms
        self.invalidate_mix_cache()
        spoken = (
            f"Seleção de intervalo cortada no cruzamento por zero com micro-crossfade de 5ms. "
            f"Ripple aplicado: história recuou {total_ripple_ms} milissegundos em sincronia."
            if is_sel
            else f"Palavra '{removed_text}' cortada com Zero-Crossing e micro-crossfade de 5ms. "
                 f"Ripple aplicado: história e efeitos ancorados recuaram {total_ripple_ms} milissegundos em sincronia."
        )
        return {"ok": True, "removed_word": removed_text, "ripple_shift_ms": total_ripple_ms, "line_id": line.id, "line_end_ms": line.end_ms, "spoken": spoken}
