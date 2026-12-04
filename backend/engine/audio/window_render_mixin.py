# Role: service
"""Mixin de serviço para higiene, automação elástica, estágio master e fatiamento de janelas."""

from __future__ import annotations

from typing import Any, List, Tuple
import numpy as np

from backend.engine.audio.facade_lookup import get_extract_event_raw_window
from backend.engine.dialogue_hygiene_policy import apply_realtime_dialogue_hygiene, resolve_effective_hygiene_mode
from backend.engine.elastic_automation_policy import apply_elastic_automation_to_signal, resolve_event_keyframes_ms
from backend.engine.event_window_slice_policy import (
    apply_window_edge_fades,
    compute_window_pan_endpoints,
    extract_event_raw_window,
)
from backend.engine.mix_anomaly_inspector_policy import apply_master_bus_stage
from backend.engine.realtime_limiter_policy import apply_realtime_master_stage
from backend.engine.scene_bus_render_service import compute_event_head_clip_ms, compute_stem_pan_weights
from backend.engine.sfx_surgical_dsp_policy import build_sfx_sidechain_duck_envelope
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, StemLayer, WordToken


class WindowRenderMixin:
    """Renderiza estágios de janela curta (`_render_fast_window`, `_render_bg_slice_for_window`) e automação."""

    def _apply_line_hygiene(self, project: ProjectModel, line: DialogueLine, audio: np.ndarray, words: List[WordToken], speaker: str) -> np.ndarray:
        spk_k = (speaker or line.speaker or "").strip().upper()
        cast_prof = project.voice_cast[spk_k].voice_profile if spk_k in project.voice_cast else None
        eff_mode = resolve_effective_hygiene_mode(
            getattr(line, "hygiene_mode", "INHERIT"),
            cast_prof,
            getattr(project.settings, "default_hygiene_mode", "SMOOTH"),
        )
        auto_rt = bool(getattr(project.settings, "auto_room_tone_enabled", True))
        return apply_realtime_dialogue_hygiene(audio, self.sr, words, line.start_ms, eff_mode, auto_room_tone=auto_rt)

    def _apply_event_elastic_automation(
        self,
        project: ProjectModel,
        evt: AnchoredEvent,
        sig: np.ndarray,
        ev_start_ms: int,
        ev_end_ms: int,
        slice_offset_samples: int = 0,
        total_event_samples: int | None = None,
    ) -> np.ndarray:
        if not getattr(evt, "automation_keyframes", None):
            return sig
        w_map = {w.id: int(w.start_ms) for a in project.acts for s in a.scenes for ln in s.lines for w in (ln.words or [])}
        l_map = {ln.id: int(ln.start_ms) for a in project.acts for s in a.scenes for ln in s.lines}
        resolved = resolve_event_keyframes_ms(evt, w_map, l_map, ev_start_ms, ev_end_ms)
        return apply_elastic_automation_to_signal(
            sig,
            self.sr,
            evt.gain_db,
            evt.pan,
            getattr(evt, "pan_end", None),
            resolved,
            slice_offset_samples=slice_offset_samples,
            total_event_samples=total_event_samples,
        )

    def _apply_project_master_stage(self, project: ProjectModel, mix_buf: np.ndarray, realtime: bool = False) -> np.ndarray:
        out = mix_buf
        if getattr(project, "master_fx_chain", None):
            res_m = self.vst_host.process_chain_with_auto_gain(out, project.master_fx_chain)
            out = res_m[0] if isinstance(res_m, tuple) else res_m
        raw_g = getattr(project.settings, "master_gain_db", None)
        raw_c = getattr(project.settings, "master_ceiling_dbtp", None)
        stage_fn = apply_realtime_master_stage if realtime else apply_master_bus_stage
        return stage_fn(
            out,
            gain_db=0.0 if raw_g is None else float(raw_g),
            ceiling_dbtp=-1.0 if raw_c is None else float(raw_c),
            mono_check=bool(getattr(project.settings, "master_mono_check", False)),
            sample_rate=self.sr,
        )

    def _render_bg_slice_for_window(
        self, project: ProjectModel, abs_start_ms: int, v_slice: np.ndarray, apply_end_fade: bool = True,
    ) -> np.ndarray:
        """Renderiza apenas a fatia de fundo correspondente à janela de `v_slice` a partir de `abs_start_ms`."""
        n_win = v_slice.shape[0]
        if n_win <= 0:
            return np.zeros_like(v_slice)
        abs_start_sample = max(0, int(self.sr * (abs_start_ms / 1000.0)))

        if not self._mix_dirty and self._cached_bg_bus is not None:
            bg_bus = self._cached_bg_bus
            bg_slice = np.zeros_like(v_slice)
            if 0 <= abs_start_sample < bg_bus.shape[0]:
                n_bg = min(n_win, bg_bus.shape[0] - abs_start_sample)
                if n_bg > 0:
                    bg_slice[:n_bg] = bg_bus[abs_start_sample : abs_start_sample + n_bg]
                    if apply_end_fade:
                        fade_len = min(n_bg, int(self.sr * 0.025))
                        if fade_len > 1:
                            bg_slice[n_bg - fade_len : n_bg] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
            return bg_slice

        win_dur_ms = int(round((n_win / float(self.sr)) * 1000.0))
        abs_end_ms = abs_start_ms + win_dur_ms + 50
        overlapping_events: List[Tuple[Any, Any, int, int]] = []
        for act in project.acts:
            for scene in act.scenes:
                for evt in scene.scene_events:
                    if evt.muted or not evt.asset_path:
                        continue
                    ev_start_ms, ev_end_ms = self.resolve_event_timeline_window(project, evt)
                    if ev_end_ms > abs_start_ms and ev_start_ms < abs_end_ms:
                        overlapping_events.append((scene, evt, ev_start_ms, ev_end_ms))
        if not overlapping_events:
            return np.zeros_like(v_slice)

        layer_map = {
            StemLayer.SFX: np.zeros((n_win, 2), dtype=np.float32),
            StemLayer.AMBIENCE: np.zeros((n_win, 2), dtype=np.float32),
            StemLayer.MUSIC: np.zeros((n_win, 2), dtype=np.float32),
        }
        win_end_sample = abs_start_sample + n_win
        ext_fn = get_extract_event_raw_window(extract_event_raw_window)

        for scene, evt, ev_start_ms, ev_end_ms in overlapping_events:
            raw_e = self._load_wav_readonly(evt.asset_path)
            if raw_e is None or raw_e.shape[0] == 0:
                continue
            head_clip_ms = compute_event_head_clip_ms(project, evt, self.find_word_by_id)
            e_sig, rel_start_samp, ev_total_samp = ext_fn(
                raw_e, sample_rate=self.sr, ev_start_ms=ev_start_ms, ev_end_ms=ev_end_ms,
                win_start_ms=abs_start_ms, win_end_ms=abs_start_ms + win_dur_ms,
                loop_scene=bool(getattr(evt, "loop_scene", False)), head_clip_ms=head_clip_ms,
                trim_start_ms=int(getattr(evt, "trim_start_ms", 0) or 0),
                trim_end_ms=int(getattr(evt, "trim_end_ms", 0) or 0),
                reverse=bool(getattr(evt, "reverse", False)),
                speed_ratio=float(getattr(evt, "speed_ratio", 1.0) or 1.0),
                pitch_semitones=float(getattr(evt, "pitch_semitones", 0.0) or 0.0), loop_xfade_ms=200,
            )
            if e_sig.shape[0] == 0:
                continue
            scene_xfade_ms = int(getattr(scene, "crossfade_ms", 1200) or 0) if scene is not None else 0
            is_bridge = bool(getattr(scene, "music_bridge", False)) if scene is not None else False
            is_bg = evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
            e_sig = apply_window_edge_fades(
                e_sig, sample_rate=self.sr, rel_start_samp=rel_start_samp, ev_total_samp=ev_total_samp,
                fade_in_ms=int(getattr(evt, "fade_in_ms", 20) or 0),
                fade_out_ms=int(getattr(evt, "fade_out_ms", 80) or 0),
                fade_curve=str(getattr(evt, "fade_curve", "S_CURVE") or "S_CURVE"),
                scene_xfade_ms=scene_xfade_ms,
                apply_scene_out_xfade=not (is_bridge and evt.layer == StemLayer.MUSIC), is_bg_layer=is_bg,
            )
            if getattr(evt, "fx_chain", None):
                res_ev = self.vst_host.process_chain_with_auto_gain(e_sig, evt.fx_chain)
                e_sig = res_ev[0] if isinstance(res_ev, tuple) else res_ev
            has_pan_kf = any(
                (kf.get("target_pan") if isinstance(kf, dict) else getattr(kf, "target_pan", None)) is not None
                for kf in (getattr(evt, "automation_keyframes", None) or [])
            )
            if has_pan_kf:
                # Evita double-panning: aplica preset espacial e ganho base sem pan; a automação aplica o pan final.
                e_sig = self.painter.apply_spatial_preset(e_sig, evt.spatial_preset, 0.0, evt.gain_db, pan_end=None, skip_pan=True)
            else:
                w_pan0, w_pan1 = compute_window_pan_endpoints(
                    evt.pan, getattr(evt, "pan_end", None), rel_start_samp, e_sig.shape[0], ev_total_samp
                )
                e_sig = self.painter.apply_spatial_preset(e_sig, evt.spatial_preset, w_pan0, evt.gain_db, pan_end=w_pan1)
            if getattr(evt, "automation_keyframes", None):
                e_sig = self._apply_event_elastic_automation(
                    project,
                    evt,
                    e_sig,
                    ev_start_ms,
                    ev_end_ms,
                    slice_offset_samples=rel_start_samp,
                    total_event_samples=ev_total_samp,
                )
            ev_s_idx = int(self.sr * (ev_start_ms / 1000.0)) + rel_start_samp
            ov_start, ov_end = max(abs_start_sample, ev_s_idx), min(win_end_sample, ev_s_idx + e_sig.shape[0])
            if ov_end > ov_start and evt.layer in layer_map:
                dst_s, dst_e = ov_start - abs_start_sample, ov_end - abs_start_sample
                src_s = ov_start - ev_s_idx
                layer_map[evt.layer][dst_s:dst_e] += e_sig[src_s : src_s + (dst_e - dst_s)]

        for layer in (StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
            if layer in project.stems and project.stems[layer].fx_chain and np.any(layer_map[layer]):
                layer_map[layer], _ = self.vst_host.process_chain_with_auto_gain(layer_map[layer], project.stems[layer].fx_chain)

        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        for layer in (StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
            if layer not in project.stems:
                continue
            bus = project.stems[layer]
            if bus.muted or (any_solo and not bool(getattr(bus, "solo", False))):
                layer_map[layer] *= 0.0
            elif bus.gain_db != 0.0 or bus.pan != 0.0:
                layer_map[layer] *= compute_stem_pan_weights(bus.gain_db, bus.pan)

        sfx_slice, amb_slice, music_slice = layer_map[StemLayer.SFX], layer_map[StemLayer.AMBIENCE], layer_map[StemLayer.MUSIC]
        if StemLayer.AMBIENCE in project.stems and np.any(amb_slice):
            amb_slice = self.painter.apply_spectral_auto_ducking(amb_slice, v_slice, project.stems[StemLayer.AMBIENCE].ducking)
        if StemLayer.MUSIC in project.stems and np.any(music_slice):
            music_slice = self.painter.apply_spectral_auto_ducking(music_slice, v_slice, project.stems[StemLayer.MUSIC].ducking)
        min_sc_win = min((float(getattr(ev, "sidechain_duck_db", 0.0) or 0.0) for _, ev, _, _ in overlapping_events if ev.layer == StemLayer.SFX), default=0.0)
        if min_sc_win < -0.1 and np.any(sfx_slice):
            sc_env_w = build_sfx_sidechain_duck_envelope(sfx_slice, self.sr, min_sc_win)
            amb_slice *= sc_env_w
            music_slice *= sc_env_w

        bg_slice = sfx_slice + amb_slice + music_slice
        if apply_end_fade:
            fade_len = min(n_win, int(self.sr * 0.025))
            if fade_len > 1:
                bg_slice[n_win - fade_len : n_win] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
        return bg_slice

    def _render_fast_window(self, project: ProjectModel, start_ms: int, dur_ms: int, realtime_master: bool = True, apply_end_fade: bool = False) -> np.ndarray:
        end_ms = start_ms + dur_ms
        n_win = max(64, int(self.sr * (dur_ms / 1000.0)))
        v_win = np.zeros((n_win, 2), dtype=np.float32)
        s0 = int(self.sr * (start_ms / 1000.0))
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if getattr(ln, "muted", False) or ln.end_ms <= start_ms or ln.start_ms >= end_ms:
                        continue
                    v_sig = self.precompose_line_monitoring_buffer(project, ln, apply_voice_bus_fx=False)
                    if v_sig.shape[0] == 0:
                        continue
                    ls = int(self.sr * (ln.start_ms / 1000.0))
                    ov_s, ov_e = max(s0, ls), min(s0 + n_win, ls + v_sig.shape[0])
                    if ov_e > ov_s:
                        v_win[ov_s - s0 : ov_e - s0] += v_sig[ov_s - ls : ov_e - ls]
        if StemLayer.VOICES in project.stems:
            vb = project.stems[StemLayer.VOICES]
            if vb.fx_chain and np.any(v_win):
                r_v = self.vst_host.process_chain_with_auto_gain(v_win, vb.fx_chain)
                v_win = r_v[0] if isinstance(r_v, tuple) else r_v
            if vb.muted:
                v_win *= 0.0
            elif vb.gain_db != 0.0 or vb.pan != 0.0:
                v_win *= compute_stem_pan_weights(vb.gain_db, vb.pan)
        bg_win = self._render_bg_slice_for_window(project, start_ms, v_win, apply_end_fade=apply_end_fade)
        if any(bool(getattr(b, "solo", False)) for b in project.stems.values()) and not bool(getattr(project.stems.get(StemLayer.VOICES), "solo", False)):
            v_win *= 0.0
        return self._apply_project_master_stage(project, v_win + bg_win, realtime=realtime_master)
