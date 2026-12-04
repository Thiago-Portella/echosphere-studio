# Role: service
"""Mixin de serviço para audição contextual in-place, micro-loop e earcons."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import numpy as np

from backend.engine.audio.facade_lookup import get_extract_event_raw_window
from backend.engine.audio.waveform_splice_policy import synthesize_earcon as _synthesize_earcon_policy
from backend.engine.event_window_slice_policy import apply_window_edge_fades, extract_event_raw_window
from backend.models.project import (
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    SpatialPreset,
    StemLayer,
    WordToken,
)


class AuditionRenderMixin:
    """Renderiza pré-escutas contextuais de SFX/fundos, micro-loop de fronteira e earcons."""

    def _slice_audition_event_window(
        self,
        s_audio: np.ndarray,
        dur_samples: int,
        use_loop: bool,
        event: Optional[AnchoredEvent],
        head_clip_ms: int = 0,
    ) -> np.ndarray:
        win_ms = max(50, int(round((max(1, int(dur_samples)) / float(self.sr)) * 1000.0)))
        trim_s = int(getattr(event, "trim_start_ms", 0) or 0) if event is not None else 0
        trim_e = int(getattr(event, "trim_end_ms", 0) or 0) if event is not None else 0
        rev = bool(getattr(event, "reverse", False)) if event is not None else False
        spd = float(getattr(event, "speed_ratio", 1.0) or 1.0) if event is not None else 1.0
        pit = float(getattr(event, "pitch_semitones", 0.0) or 0.0) if event is not None else 0.0
        ext_fn = get_extract_event_raw_window(extract_event_raw_window)
        seg, rel_s, ev_tot = ext_fn(
            s_audio, sample_rate=self.sr, ev_start_ms=0, ev_end_ms=win_ms,
            win_start_ms=0, win_end_ms=win_ms, loop_scene=bool(use_loop),
            head_clip_ms=max(0, int(head_clip_ms or 0)), trim_start_ms=trim_s,
            trim_end_ms=trim_e, reverse=rev, speed_ratio=spd, pitch_semitones=pit,
        )
        if seg.shape[0] > 0 and event is not None:
            seg = apply_window_edge_fades(
                seg, self.sr, rel_s, ev_tot,
                fade_in_ms=int(getattr(event, "fade_in_ms", 20) or 0),
                fade_out_ms=int(getattr(event, "fade_out_ms", 80) or 0),
                fade_curve=str(getattr(event, "fade_curve", "S_CURVE") or "S_CURVE"),
            )
        return seg

    def _process_audition_candidate_signal(
        self,
        project: ProjectModel,
        s_audio: np.ndarray,
        dur_samples: int,
        use_loop: bool,
        event: Optional[AnchoredEvent],
        fx_chain: Optional[List[PluginInstance]],
        spatial_preset: SpatialPreset,
        pan: float,
        gain_db: float,
        pan_end: Optional[float],
    ) -> np.ndarray:
        s_sig = self._slice_audition_event_window(s_audio, dur_samples, use_loop, event, head_clip_ms=0)
        if fx_chain:
            res_fx = self.vst_host.process_chain_with_auto_gain(s_sig, fx_chain)
            s_sig = res_fx[0] if isinstance(res_fx, tuple) else res_fx
        kfs = getattr(event, "automation_keyframes", None) or [] if event is not None else []
        has_pan_kf = any(
            (kf.get("target_pan") if isinstance(kf, dict) else getattr(kf, "target_pan", None)) is not None
            for kf in kfs
        )
        s_sig = self.painter.apply_spatial_preset(
            s_sig,
            spatial_preset,
            0.0 if has_pan_kf else float(pan or 0.0),
            gain_db,
            pan_end=None if has_pan_kf else pan_end,
            skip_pan=has_pan_kf,
        )
        if event is not None and kfs:
            ev_start_ms, ev_end_ms = self.resolve_event_timeline_window(project, event)
            total_event_samples = max(s_sig.shape[0], int(self.sr * (max(1, ev_end_ms - ev_start_ms) / 1000.0)))
            s_sig = self._apply_event_elastic_automation(
                project, event, s_sig, ev_start_ms, ev_end_ms, total_event_samples=total_event_samples
            )
        return s_sig

    def _load_audition_voice_audio(self, project: ProjectModel, line: Optional[DialogueLine]) -> Optional[np.ndarray]:
        if line is None:
            return None
        has_enabled_tracks = any(t.enabled for t in (getattr(line, "voice_tracks", None) or []))
        if has_enabled_tracks:
            comp_v = self.precompose_line_monitoring_buffer(project, line)
            if comp_v.shape[0] > 0:
                return comp_v
        if line.audio_path:
            return self._load_wav_cached(line.audio_path)
        return None

    def render_audition_in_place(
        self,
        project: ProjectModel,
        candidate_sfx: Dict[str, Any],
        word_id: Optional[str] = None,
        offset_ms: int = 0,
        layer: StemLayer = StemLayer.SFX,
        spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE,
        gain_db: float = -2.0,
        pan: float = 0.0,
        loop_scene: Optional[bool] = None,
        fx_chain: Optional[List[PluginInstance]] = None,
        pan_end: Optional[float] = None,
        event: Optional[AnchoredEvent] = None,
    ) -> Dict[str, Any]:
        """Mistura o contexto da palavra atual com o efeito/fundo candidato e reproduz imediatamente."""
        _, line, word = self.find_word_by_id(project, word_id or project.selected_word_id)
        word_label = word.text if word else "ponto atual"
        eff_offset_ms = int(offset_ms or 0)
        is_bg_layer = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        sync_ms = 0 if (is_bg_layer or eff_offset_ms != 0) else int(candidate_sfx.get("sync_point_ms", 0))
        v_audio = self._load_audition_voice_audio(project, line)
        sfx_path = candidate_sfx.get("file_path", "")
        s_audio = self._load_wav_readonly(sfx_path)
        use_loop = bool(is_bg_layer if loop_scene is None else loop_scene)

        if eff_offset_ms < 0:
            pre_roll_ms = min(abs(eff_offset_ms), 4000)
            dur_samples = int(self.sr * ((pre_roll_ms + 2000) / 1000.0))
            v_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            bg_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            voice_entry_sample = int(self.sr * (pre_roll_ms / 1000.0))
            if line and v_audio is not None:
                word_offset_ms = max(0, (word.start_ms if word else 0) - line.start_ms)
                word_sample_in_line = int(self.sr * (word_offset_ms / 1000.0))
                v_slice = v_audio[word_sample_in_line:, :2]
                n_v = min(dur_samples - voice_entry_sample, v_slice.shape[0])
                if n_v > 0:
                    v_bus[voice_entry_sample : voice_entry_sample + n_v] = v_slice[:n_v] * 0.85
            if s_audio is not None and s_audio.shape[0] > 0:
                s_sig = self._process_audition_candidate_signal(
                    project, s_audio, dur_samples, use_loop, event, fx_chain, spatial_preset, pan, gain_db, pan_end
                )
                n_s = min(dur_samples, s_sig.shape[0])
                if n_s > 0:
                    bg_bus[:n_s] = s_sig[:n_s]
                if is_bg_layer and layer in project.stems and np.any(v_bus):
                    bg_bus = self.painter.apply_spectral_auto_ducking(bg_bus, v_bus, project.stems[layer].ducking)
            self._play_buffer_nonblocking(np.clip(v_bus + bg_bus, -0.98, 0.98))
            pre_sec = abs(eff_offset_ms) / 1000.0
            return {
                "ok": True, "word": word_label, "sfx_name": candidate_sfx.get("name", ""),
                "sync_point_ms": sync_ms, "offset_ms": eff_offset_ms, "layer": layer.value,
                "spoken": f"Pré-escuta no contexto: '{candidate_sfx.get('name')}' ({layer.value}) iniciando {pre_sec:.1f}s antes da palavra '{word_label}'.",
            }

        dur_samples = int(self.sr * 2.2)
        mix = np.zeros((dur_samples, 2), dtype=np.float32)
        anchor_sample = int(self.sr * 0.7)
        if line and v_audio is not None:
            word_offset_ms = max(0, (word.start_ms if word else 0) - line.start_ms)
            word_sample_in_line = int(self.sr * (word_offset_ms / 1000.0))
            v_ins = max(0, anchor_sample - word_sample_in_line)
            v_src = max(0, word_sample_in_line - anchor_sample)
            v_len = min(dur_samples - v_ins, v_audio.shape[0] - v_src)
            if v_len > 0:
                mix[v_ins : v_ins + v_len] += v_audio[v_src : v_src + v_len, :2] * 0.8
        if s_audio is not None and s_audio.shape[0] > 0:
            sync_sample = int(self.sr * (sync_ms / 1000.0))
            offset_sample = int(self.sr * (eff_offset_ms / 1000.0))
            insert_start = max(0, min(dur_samples, anchor_sample - sync_sample + offset_sample))
            avail = max(0, dur_samples - insert_start)
            if avail > 0:
                s_sig = self._process_audition_candidate_signal(
                    project, s_audio, avail, use_loop, event, fx_chain, spatial_preset, pan, gain_db, pan_end
                )
                n_copy = min(avail, s_sig.shape[0])
                if n_copy > 0:
                    mix[insert_start : insert_start + n_copy] += s_sig[:n_copy, :2]
        self._play_buffer_nonblocking(mix)
        return {
            "ok": True, "word": word_label, "sfx_name": candidate_sfx.get("name", ""),
            "sync_point_ms": sync_ms, "offset_ms": eff_offset_ms, "layer": layer.value,
            "spoken": f"Pré-escuta no contexto: '{candidate_sfx.get('name')}' sincronizado pelo pico de impacto ({sync_ms} ms) na palavra '{word_label}'.",
        }

    def preview_cut_boundary_microloop(self, project: ProjectModel, word_id: Optional[str] = None) -> Dict[str, Any]:
        """Toca em loop os 150ms antes e 150ms depois do corte com micro-crossfade de 5ms."""
        _, line, word = self.find_word_by_id(project, word_id or project.selected_word_id)
        if not line or not word:
            return {"ok": False, "spoken": "Selecione uma palavra para ouvir a fronteira de corte."}

        zero_sample = 0
        if line.audio_path:
            audio = self._load_wav_cached(line.audio_path)
            if audio is not None and audio.shape[0] > 0:
                rel_ms = max(0, word.start_ms - line.start_ms)
                zero_sample = self.dsp.find_nearest_zero_crossing(audio, int(self.sr * (rel_ms / 1000.0)))
                window = int(self.sr * 0.15)
                pre = audio[max(0, zero_sample - window) : zero_sample]
                post_zero = self.dsp.find_nearest_zero_crossing(audio, int(self.sr * (max(0, word.end_ms - line.start_ms) / 1000.0)))
                post = audio[post_zero : min(audio.shape[0], post_zero + window)]
                if pre.shape[0] > 0 and post.shape[0] > 0:
                    xfade_l = min(pre.shape[0], post.shape[0]) if min(pre.shape[0], post.shape[0]) < max(8, int(self.sr * 0.005)) else max(8, int(self.sr * 0.005))
                    f_out = np.linspace(1.0, 0.0, xfade_l, dtype=np.float32)[:, None]
                    f_in = np.linspace(0.0, 1.0, xfade_l, dtype=np.float32)[:, None]
                    preview_buf = np.vstack([pre[:-xfade_l], pre[-xfade_l:] * f_out + post[:xfade_l] * f_in, post[xfade_l:]])
                else:
                    preview_buf = audio[: window * 2]
                if preview_buf.shape[0] > 32:
                    preview_buf = self._apply_fade_edges_stereo(preview_buf, self.sr, fade_ms=2.0)
                self._play_buffer_nonblocking(preview_buf, abs_start_ms=None, loop=True)

        return {
            "ok": True, "word": word.text, "zero_crossing_sample": zero_sample, "loop": True, "crossfade_ms": 5,
            "spoken": f"Micro-Loop de Fronteira para '{word.text}': corte alinhado no cruzamento por zero (amostra {zero_sample}, zero estalo).",
        }

    def preview_sfx_isolated(self, candidate_sfx: Dict[str, Any]) -> Dict[str, Any]:
        """Toca apenas o efeito sonoro selecionado quando o usuário aperta Espaço (< 1ms via RAM)."""
        s_audio = self._load_wav_cached(candidate_sfx.get("file_path", ""))
        if s_audio is not None:
            self._play_buffer_nonblocking(s_audio * 0.85)
        return {"ok": True, "sfx_name": candidate_sfx.get("name", ""), "spoken": f"Ouvindo efeito: {candidate_sfx.get('name', '')}."}

    def synthesize_earcon(self, kind: str = "marker") -> np.ndarray:
        """Gera micro-sinais acústicos de 30ms ('marker', 'boundary' ou 'clipping')."""
        return _synthesize_earcon_policy(kind, self.sr)

    def play_earcon(self, kind: str = "marker") -> np.ndarray:
        """Gera e reproduz micro-sinais acústicos de 30ms."""
        buf = self.synthesize_earcon(kind)
        self._play_buffer_nonblocking(buf)
        return buf
