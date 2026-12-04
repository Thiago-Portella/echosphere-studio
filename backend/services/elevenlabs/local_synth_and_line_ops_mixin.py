# Role: service
"""Mixin de síntese vocal local expressiva e utilitários de linha/ripple/âncoras."""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import soundfile as sf

from backend.models.project import DialogueLine, ProjectModel, Scene
from backend.services.elevenlabs_anchor_policy import apply_word_timings_preserving_anchors


class LocalSynthAndLineOpsMixin:
    """Sintetizador vocal offline expressivo e operações estruturais em falas da cena."""

    def _synthesize_expressive_local_take(
        self,
        text: str,
        voice_id: str,
        emotion_cue: str,
        take_seed: int,
        out_wav_path: Path,
    ) -> Tuple[int, List[Tuple[str, int, int]]]:
        """Sintetizador vocal expressivo local (sem custo de API) com timestamps por palavra."""
        clean_words = [w for w in re.sub(r"\[[^\]]*\]", " ", text).split() if w.strip()]
        if not clean_words:
            clean_words = text.split() or ["fala"]

        voice_spec = next((v for v in self.VOICE_CATALOG if v["voice_id"] == voice_id), self.VOICE_CATALOG[0])
        base_f0 = float(voice_spec.get("pitch_hz", 115.0))

        speed_factor = 1.0
        breathiness = 0.04
        vibrato_depth = 3.0
        if emotion_cue == "URGENTE":
            speed_factor = 0.82
            base_f0 *= 1.12
            vibrato_depth = 5.5
        elif emotion_cue == "SUSSURRANDO":
            speed_factor = 1.12
            breathiness = 0.22
            vibrato_depth = 1.5
        elif emotion_cue == "ASSUSTADO":
            speed_factor = 0.88
            base_f0 *= 1.18
            vibrato_depth = 8.5
        elif emotion_cue == "IRONICO":
            speed_factor = 1.05
            base_f0 *= 1.02
            vibrato_depth = 3.5
        elif emotion_cue == "EPICO":
            speed_factor = 1.10
            base_f0 *= 0.95
            vibrato_depth = 4.0
        elif emotion_cue == "MELANCOLICO":
            speed_factor = 1.20
            base_f0 *= 0.90
            breathiness = 0.12
            vibrato_depth = 4.5
        elif emotion_cue == "SOLENE":
            speed_factor = 1.15
            base_f0 *= 0.92

        rng = np.random.default_rng(abs(hash(f"{text}_{voice_id}_{emotion_cue}_{take_seed}")) % (2**32))

        word_timings: List[Tuple[str, int, int]] = []
        curr_ms = 60
        for w in clean_words:
            base_w_dur = int((210 + min(len(w), 12) * 28) * speed_factor)
            jitter = int(rng.integers(-15, 20))
            w_dur = max(160, base_w_dur + jitter)
            word_timings.append((w, curr_ms, curr_ms + w_dur))
            curr_ms += w_dur + int(35 * speed_factor)

        total_dur_ms = curr_ms + 140
        n_samples = int(self.sr * (total_dur_ms / 1000.0))
        sig = np.zeros(n_samples, dtype=np.float32)

        for idx, (_, s_ms, e_ms) in enumerate(word_timings):
            s_idx = int(self.sr * (s_ms / 1000.0))
            e_idx = min(n_samples, int(self.sr * (e_ms / 1000.0)))
            seg_len = e_idx - s_idx
            if seg_len <= 10:
                continue

            t = np.linspace(0, (e_ms - s_ms) / 1000.0, seg_len, endpoint=False)
            f0 = base_f0 * (1.0 + 0.04 * np.sin(idx * 1.3))
            vib = vibrato_depth * np.sin(2 * np.pi * 5.5 * t)
            glottal = (
                0.55 * np.sin(2 * np.pi * (f0 + vib) * t)
                + 0.28 * np.sin(2 * np.pi * 2.0 * f0 * t)
                + 0.14 * np.sin(2 * np.pi * 3.0 * f0 * t)
            )
            if emotion_cue == "SUSSURRANDO":
                glottal *= 0.35

            air = rng.normal(0, breathiness, seg_len).astype(np.float32)
            env = np.sin(np.pi * np.linspace(0, 1, seg_len)) ** 0.65
            sig[s_idx:e_idx] = (glottal + air) * env * 0.42

        stereo = np.column_stack([sig, sig]).astype(np.float32)
        sf.write(str(out_wav_path), stereo, self.sr)
        return total_dur_ms, word_timings

    def _apply_word_timings_preserving_anchors(
        self,
        scene: Scene,
        line: DialogueLine,
        word_timings_rel_ms: List[Tuple[str, int, int]],
        project: Optional[ProjectModel] = None,
    ) -> None:
        apply_word_timings_preserving_anchors(scene, line, word_timings_rel_ms, project=project)

    def _rebuild_words_preserving_anchors(
        self,
        scene: Scene,
        line: DialogueLine,
        text: str,
        start_ms: int,
        end_ms: int,
        project: Optional[ProjectModel] = None,
    ) -> None:
        dur_ms = max(600, end_ms - start_ms)
        rel_timings = self._estimate_word_timings_proportional(text, dur_ms)
        self._apply_word_timings_preserving_anchors(scene, line, rel_timings, project=project)

    def _ripple_subsequent_lines(self, project: ProjectModel, changed_line_id: str, delta_ms: int) -> None:
        if delta_ms == 0:
            return
        seen_target = False
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == changed_line_id:
                        seen_target = True
                        continue
                    if seen_target:
                        ln.start_ms = max(0, ln.start_ms + delta_ms)
                        ln.end_ms = max(ln.start_ms + 200, ln.end_ms + delta_ms)
                        seen_tokens: set[int] = set()
                        for w in ln.words:
                            if id(w) not in seen_tokens:
                                w.start_ms = max(0, w.start_ms + delta_ms)
                                w.end_ms = max(w.start_ms + 80, w.end_ms + delta_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens:
                                    tw.start_ms = max(0, tw.start_ms + delta_ms)
                                    tw.end_ms = max(tw.start_ms + 80, tw.end_ms + delta_ms)
                                    seen_tokens.add(id(tw))
                            for uw in getattr(trk, "unaligned_words", []) or []:
                                if id(uw) not in seen_tokens:
                                    uw.start_ms = max(0, uw.start_ms + delta_ms)
                                    uw.end_ms = max(uw.start_ms + 80, uw.end_ms + delta_ms)
                                    seen_tokens.add(id(uw))
                        for mk in ln.acoustic_markers:
                            mk.start_ms = max(0, mk.start_ms + delta_ms)
                            mk.end_ms = max(mk.start_ms + 40, mk.end_ms + delta_ms)

    def _find_line_and_scene(
        self,
        project: ProjectModel,
        line_id: Optional[str],
    ) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
        if not line_id:
            return None, None
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id:
                        return sc, ln
        return None, None
