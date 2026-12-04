# Role: service
"""Mixin de serviço para renderização de mixagem completa, cenas isoladas e barramentos de voz."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf

from backend.engine.scene_bus_render_service import (
    compute_stem_pan_weights, ensure_stereo_f32, process_voice_unit_signal, render_single_scene_buses,
)
from backend.engine.scene_convolution_policy import (
    apply_scene_ir_convolution, build_synthetic_scene_ir, compute_distance_acoustic_send,
)
from backend.engine.sfx_surgical_dsp_policy import build_sfx_sidechain_duck_envelope
from backend.models.project import DialogueLine, ProjectModel, Scene, StemLayer


def _place_signal_in_bus(buf: np.ndarray, sig: np.ndarray, abs_ms: int, t_start_ms: int, sr: int) -> None:
    sig_st = ensure_stereo_f32(sig)
    if abs_ms < t_start_ms:
        cut_s = int(sr * ((t_start_ms - abs_ms) / 1000.0))
        sig_st = sig_st[cut_s:] if cut_s < sig_st.shape[0] else np.zeros((0, 2), dtype=np.float32)
        rel_s = 0
    else:
        rel_s = max(0, int(sr * ((abs_ms - t_start_ms) / 1000.0)))
    n_c = min(buf.shape[0] - rel_s, sig_st.shape[0])
    if n_c > 0 and rel_s < buf.shape[0]:
        buf[rel_s : rel_s + n_c] += sig_st[:n_c]


class MixRenderMixin:
    """Renderiza barramentos isolados por cena/personagem e a mixagem completa com cache LRU."""

    def _apply_stems_and_ducking(
        self, project: ProjectModel, voice_bus: np.ndarray, sfx_bus: np.ndarray,
        amb_bus: np.ndarray, music_bus: np.ndarray, sfx_sidechain_bus: np.ndarray, max_sidechain_duck_db: float,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        buses = {StemLayer.VOICES: voice_bus, StemLayer.SFX: sfx_bus, StemLayer.AMBIENCE: amb_bus, StemLayer.MUSIC: music_bus}
        for layer in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
            if layer in project.stems and project.stems[layer].fx_chain:
                buses[layer], _ = self.vst_host.process_chain_with_auto_gain(buses[layer], project.stems[layer].fx_chain)

        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        voice_bus_for_ducking = buses[StemLayer.VOICES].copy()
        for layer, bus in project.stems.items():
            if layer not in buses:
                continue
            if bool(bus.muted) or (any_solo and not bool(getattr(bus, "solo", False))):
                buses[layer] *= 0.0
                if layer == StemLayer.VOICES and bus.muted:
                    voice_bus_for_ducking *= 0.0
                continue
            if bus.gain_db != 0.0 or bus.pan != 0.0:
                pan_weights = compute_stem_pan_weights(bus.gain_db, bus.pan)
                buses[layer] *= pan_weights
                if layer == StemLayer.VOICES:
                    voice_bus_for_ducking *= pan_weights

        voice_bus, sfx_bus = buses[StemLayer.VOICES], buses[StemLayer.SFX]
        amb_bus, music_bus = buses[StemLayer.AMBIENCE], buses[StemLayer.MUSIC]
        if StemLayer.AMBIENCE in project.stems and np.any(amb_bus):
            amb_bus = self.painter.apply_spectral_auto_ducking(amb_bus, voice_bus_for_ducking, project.stems[StemLayer.AMBIENCE].ducking)
        if StemLayer.MUSIC in project.stems and np.any(music_bus):
            music_bus = self.painter.apply_spectral_auto_ducking(music_bus, voice_bus_for_ducking, project.stems[StemLayer.MUSIC].ducking)
        if max_sidechain_duck_db < -0.1 and np.any(sfx_sidechain_bus):
            sc_env = build_sfx_sidechain_duck_envelope(sfx_sidechain_bus, self.sr, max_sidechain_duck_db)
            amb_bus *= sc_env
            music_bus *= sc_env

        voice_bus = np.clip(np.nan_to_num(voice_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        bg_bus = np.clip(np.nan_to_num(sfx_bus + amb_bus + music_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        return voice_bus, bg_bus, sfx_bus, amb_bus, music_bus

    def _get_or_render_scene_entry(self, project: ProjectModel, scene: Scene, min_samples: int) -> Any:
        sc_sig = self._scene_mix_cache.compute_scene_signature(project, scene)
        entry = self._scene_mix_cache.get_entry(scene.id, sc_sig)
        if entry is None:
            entry = render_single_scene_buses(self, project, scene, min_samples, sc_sig)
            self._scene_mix_cache.put(
                scene.id, sc_sig, entry.voice_bus, entry.sfx_bus, entry.amb_bus, entry.music_bus,
                start_sample=entry.start_sample, sfx_sidechain_bus=entry.sfx_sidechain_bus,
                max_sidechain_duck_db=entry.max_sidechain_duck_db,
            )
        return entry

    def render_isolated_scene_buses(
        self, project: ProjectModel, scene: Scene, s_samp: int, e_samp: int
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Renderiza os barramentos isolados de uma única cena em `[s_samp, e_samp]` sem vazamento vizinho."""
        win_len = max(0, int(e_samp) - int(s_samp))
        if win_len <= 0:
            z = np.zeros((0, 2), dtype=np.float32)
            return z, z.copy(), z.copy(), z.copy(), z.copy()
        with self._render_lock:
            entry = self._get_or_render_scene_entry(project, scene, max(int(e_samp), int(self.sr * 20)) + self.sr * 5)
        v_buf = np.zeros((win_len, 2), dtype=np.float32)
        s_buf = np.zeros((win_len, 2), dtype=np.float32)
        a_buf = np.zeros((win_len, 2), dtype=np.float32)
        m_buf = np.zeros((win_len, 2), dtype=np.float32)
        sc_buf = np.zeros((win_len, 2), dtype=np.float32)
        ov_s = max(int(s_samp), int(entry.start_sample))
        ov_e = min(int(e_samp), int(entry.start_sample) + int(entry.voice_bus.shape[0]))
        if ov_e > ov_s:
            d0, d1 = ov_s - int(s_samp), ov_e - int(s_samp)
            r0, r1 = ov_s - int(entry.start_sample), ov_e - int(entry.start_sample)
            v_buf[d0:d1] += entry.voice_bus[r0:r1]
            s_buf[d0:d1] += entry.sfx_bus[r0:r1]
            a_buf[d0:d1] += entry.amb_bus[r0:r1]
            m_buf[d0:d1] += entry.music_bus[r0:r1]
            if entry.sfx_sidechain_bus is not None and entry.sfx_sidechain_bus.shape[0] >= r1:
                sc_buf[d0:d1] += entry.sfx_sidechain_bus[r0:r1]
        return self._apply_stems_and_ducking(project, v_buf, s_buf, a_buf, m_buf, sc_buf, entry.max_sidechain_duck_db)

    def render_isolated_scene_master(self, project: ProjectModel, scene: Scene, s_samp: int, e_samp: int) -> np.ndarray:
        """Renderiza apenas uma cena isolada em `[s_samp, e_samp]` sem vazamento de cenas vizinhas."""
        win_len = max(0, int(e_samp) - int(s_samp))
        if win_len <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        v_buf, bg_buf, _, _, _ = self.render_isolated_scene_buses(project, scene, s_samp, e_samp)
        return self._apply_project_master_stage(project, v_buf + bg_buf)

    def render_isolated_character_bus(
        self, project: ProjectModel, char_name: str, lines_for_subs: List[DialogueLine],
        target_scenes: List[Scene], t_start_ms: int, win_samples: int,
    ) -> np.ndarray:
        """Renderiza o barramento isolado de um personagem com higiene, distância, voice_cast e convolução IR."""
        char_buf = np.zeros((max(0, int(win_samples)), 2), dtype=np.float32)
        if char_buf.shape[0] <= 0:
            return char_buf
        line_scene_map = {ln.id: sc for sc in target_scenes for ln in sc.lines}
        char_rev_by_scene: Dict[str, np.ndarray] = {}

        for line in lines_for_subs:
            if getattr(line, "muted", False):
                continue
            sc_ln = line_scene_map.get(line.id)
            sc_rev_wet = 18.0 if (sc_ln is None or getattr(sc_ln, "reverb_wet_pct", None) is None) else float(sc_ln.reverb_wet_pct)
            is_dry_b = sc_ln is not None and str(getattr(sc_ln, "environment_preset", "")).lower().startswith(("estúdio seco", "estudio seco"))
            tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
            if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks:
                matched = [t for t in tracks if t.id == getattr(line, "active_track_id", None)]
                tracks = matched[:1] if matched else tracks[:1]
            units = (
                [(trk, ti, len(tracks)) for ti, trk in enumerate(tracks) if (getattr(trk, "speaker", None) or line.speaker or "").strip().upper() == char_name]
                if tracks else ([(None, 0, 1)] if (line.speaker or "").strip().upper() == char_name else [])
            )
            for trk, ti, n_trks in units:
                res_u = process_voice_unit_signal(self, project, line, trk, ti, n_trks, apply_hygiene=True)
                if res_u is None:
                    continue
                sig, d_pct, abs_s_samp = res_u
                abs_ms = int(round((abs_s_samp / float(self.sr)) * 1000.0))
                _place_signal_in_bus(char_buf, sig, abs_ms, t_start_ms, self.sr)
                if sc_ln is not None:
                    _, wet_s, _ = compute_distance_acoustic_send(d_pct, sc_rev_wet)
                    wet_s = min(wet_s, 0.04) if is_dry_b else wet_s
                    if wet_s > 1e-4:
                        rev_b = char_rev_by_scene.setdefault(sc_ln.id, np.zeros_like(char_buf))
                        _place_signal_in_bus(rev_b, sig * float(wet_s), abs_ms, t_start_ms, self.sr)

        for sc_id_r, send_b in char_rev_by_scene.items():
            sc_obj = next((s for s in target_scenes if s.id == sc_id_r), None)
            pk_s = float(np.max(np.abs(send_b))) if send_b.size else 0.0
            if sc_obj is not None and pk_s > 1e-7:
                c_ir = self._load_wav_cached(sc_obj.custom_ir_path) if getattr(sc_obj, "custom_ir_path", None) else None
                if c_ir is None:
                    c_ir = build_synthetic_scene_ir(sc_obj.environment_preset, self.sr)
                raw_sp = getattr(sc_obj, "spillover_tail_ms", None)
                tail_s = max(0, int(self.sr * ((800 if raw_sp is None else int(raw_sp)) / 1000.0)))
                k_sc = max(1.0, pk_s * 8.0)
                conv = apply_scene_ir_convolution(send_b / k_sc, c_ir, 1.0, sample_rate=self.sr, tail_samples=tail_s)
                n_w = min(char_buf.shape[0], conv.shape[0])
                char_buf[:n_w] += (conv[:n_w] - (send_b[:n_w] / k_sc)) * k_sc
        return np.clip(np.nan_to_num(char_buf, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)

    def render_full_mix(self, project: ProjectModel, export_filename: Optional[str] = None, compute_health_report: bool = True) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
        """Renderiza as 4 camadas com cache local LRU por cena, envio IR individual e Auto-Ducking."""
        with self._render_lock:
            if not self._mix_dirty and not export_filename and self._cached_mix_project_id == getattr(project, "id", None) and self._cached_voice_bus is not None and self._cached_bg_bus is not None and self._cached_report is not None:
                return self._cached_voice_bus.copy(), self._cached_bg_bus.copy(), dict(self._cached_report)
            self._cached_mix_project_id = getattr(project, "id", None)
            self._sync_line_durations_and_prevent_overlap(project)

            total_ms = 14000
            for act in project.acts:
                for scene in act.scenes:
                    raw_spill = getattr(scene, "spillover_tail_ms", None)
                    extra_sc = (800 if raw_spill is None else int(raw_spill)) + int(getattr(scene, "outro_postroll_ms", 0) or 0)
                    for line in scene.lines:
                        total_ms = max(total_ms, line.end_ms + 1000 + extra_sc)
                    for evt in getattr(scene, "scene_events", []) or []:
                        if not evt.muted and evt.asset_path:
                            total_ms = max(total_ms, self.resolve_event_timeline_window(project, evt)[1] + 500)

            total_samples = int(self.sr * (total_ms / 1000.0))
            voice_bus = np.zeros((total_samples, 2), dtype=np.float32)
            sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
            sfx_sidechain_bus = np.zeros((total_samples, 2), dtype=np.float32)
            amb_bus = np.zeros((total_samples, 2), dtype=np.float32)
            music_bus = np.zeros((total_samples, 2), dtype=np.float32)
            max_sidechain_duck_db = 0.0

            for act in project.acts:
                for scene in act.scenes:
                    entry = self._get_or_render_scene_entry(project, scene, total_samples)
                    s0 = int(entry.start_sample)
                    n_put = min(total_samples - s0, entry.voice_bus.shape[0]) if 0 <= s0 < total_samples else 0
                    if n_put > 0:
                        voice_bus[s0 : s0 + n_put] += entry.voice_bus[:n_put]
                        sfx_bus[s0 : s0 + n_put] += entry.sfx_bus[:n_put]
                        amb_bus[s0 : s0 + n_put] += entry.amb_bus[:n_put]
                        music_bus[s0 : s0 + n_put] += entry.music_bus[:n_put]
                        if entry.sfx_sidechain_bus is not None and entry.sfx_sidechain_bus.shape[0] >= n_put:
                            sfx_sidechain_bus[s0 : s0 + n_put] += entry.sfx_sidechain_bus[:n_put]
                    if entry.max_sidechain_duck_db < -0.1:
                        max_sidechain_duck_db = min(max_sidechain_duck_db, entry.max_sidechain_duck_db)

            voice_bus = np.clip(np.nan_to_num(voice_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
            voice_bus, bg_bus, sfx_bus, amb_bus, music_bus = self._apply_stems_and_ducking(
                project, voice_bus, sfx_bus, amb_bus, music_bus, sfx_sidechain_bus, max_sidechain_duck_db
            )
            master_mix = self._apply_project_master_stage(project, voice_bus + bg_bus)
            report = self.dsp.measure_mix_health(voice_bus, bg_bus) if compute_health_report else {}
            self._cached_voice_bus, self._cached_bg_bus = voice_bus, bg_bus
            self._cached_sfx_bus, self._cached_amb_bus, self._cached_music_bus = sfx_bus, amb_bus, music_bus
            self._cached_mix_master, self._cached_report, self._mix_dirty = master_mix, report, False
            if export_filename:
                out_path = self.exports_dir / export_filename
                sf.write(str(out_path), self._cached_mix_master, self.sr)
                report["exported_path"] = str(out_path)
            return voice_bus, bg_bus, report
