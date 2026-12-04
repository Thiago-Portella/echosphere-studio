# Role: service
"""Serviço de renderização por cena local, envio individual de IR e eventos de áudio."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.loop_crossfade_policy import render_seamless_loop
from backend.engine.scene_convolution_policy import (
    apply_distance_air_absorption, apply_scene_ir_convolution, build_synthetic_scene_ir, compute_distance_acoustic_send, resolve_chain_distance_pct,
)
from backend.engine.scene_mix_cache import CachedSceneMix
from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform
from backend.engine.spatial_stack_policy import filter_cast_chain_for_line, resolve_chorus_track_pan, resolve_effective_spatial_preset
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, StemLayer, VoiceTrack


def ensure_stereo_f32(audio: Optional[np.ndarray]) -> np.ndarray:
    """Converte sinal 1D, (N, 1) ou multi-canal para matriz estéreo `(N, 2)` float32 finita."""
    if audio is None or audio.size == 0: return np.zeros((0, 2), dtype=np.float32)
    clean = np.nan_to_num(np.asarray(audio, dtype=np.float32), copy=False, nan=0.0, posinf=0.98, neginf=-0.98)
    if clean.ndim == 1: return np.ascontiguousarray(np.column_stack([clean, clean]), dtype=np.float32)
    if clean.shape[1] == 1: return np.ascontiguousarray(np.column_stack([clean[:, 0], clean[:, 0]]), dtype=np.float32)
    return np.ascontiguousarray(clean[:, :2], dtype=np.float32)


def compute_stem_pan_weights(gain_db: float, pan: float) -> np.ndarray:
    """Calcula pesos L/R igual-potência sem boost positivo nas bordas ou salto em pan=0."""
    gain_lin, p = 10.0 ** (float(gain_db) / 20.0), max(-1.0, min(1.0, float(pan)))
    if abs(p) <= 1e-4: return np.array([gain_lin, gain_lin], dtype=np.float32)
    ang = (p + 1.0) * (math.pi / 4.0)
    return np.array([math.cos(ang) * gain_lin, math.sin(ang) * gain_lin], dtype=np.float32)


def find_cast_member(project: ProjectModel, speaker: Optional[str]) -> Optional[Any]:
    """Localiza membro do elenco (`voice_cast`) pelo nome normalizado."""
    key = (speaker or "").strip().upper()
    if not key or not project.voice_cast:
        return None
    return project.voice_cast.get(key) or next((m for k, m in project.voice_cast.items() if str(k).strip().upper() == key), None)


def resolve_hierarchical_voice_params(
    project: ProjectModel, line: DialogueLine, speaker: Optional[str], track: Optional[VoiceTrack] = None
) -> Tuple[float, float]:
    """Resolve `(pan, gain_db)` na hierarquia Track -> Line -> VoiceCastMember sem somar em dobro."""
    cast = find_cast_member(project, speaker or line.speaker)
    c_pan = float(getattr(cast, "pan", 0.0) or 0.0) if cast is not None else 0.0
    c_gain = float(getattr(cast, "gain_db", 0.0) or 0.0) if cast is not None else 0.0
    l_exp = bool(getattr(line, "spatial_explicitly_set", False))
    l_pan, l_gain = float(getattr(line, "pan", 0.0) or 0.0), float(getattr(line, "gain_db", 0.0) or 0.0)
    if track is None:
        return (l_pan if (l_exp or abs(l_pan) > 1e-4) else c_pan), (l_gain if (l_exp or abs(l_gain) > 1e-4) else c_gain)
    t_exp = bool(getattr(track, "spatial_explicitly_set", False))
    t_pan, t_gain = float(getattr(track, "pan", 0.0) or 0.0), float(getattr(track, "gain_db", 0.0) or 0.0)
    if t_exp:
        return t_pan, t_gain
    if l_exp:
        return (t_pan if abs(t_pan) > 1e-4 else l_pan), (t_gain if abs(t_gain) > 1e-4 else l_gain)
    return (t_pan if abs(t_pan) > 1e-4 else (l_pan if abs(l_pan) > 1e-4 else c_pan)), (t_gain if abs(t_gain) > 1e-4 else (l_gain if abs(l_gain) > 1e-4 else c_gain))


def compute_event_head_clip_ms(project: ProjectModel, event: AnchoredEvent, find_word_fn: Any) -> int:
    """Retorna ms a cortar do início do SFX quando `offset_ms==0` e `sync_point_ms > word.start_ms`."""
    if event.layer != StemLayer.SFX or int(getattr(event, "offset_ms", 0) or 0) != 0 or not event.anchor_word_id:
        return 0
    _, _, word = find_word_fn(project, event.anchor_word_id)
    eff_sync = int(getattr(event, "sync_point_ms", 0) or 0)
    return (eff_sync - int(word.start_ms)) if (word is not None and eff_sync > int(word.start_ms)) else 0


def render_scene_event_audio(
    engine: Any, project: ProjectModel, scene: Optional[Scene], evt: AnchoredEvent, ev_start_ms: int, ev_end_ms: int
) -> Optional[np.ndarray]:
    """Renderiza evento ancorado (cirurgia, recorte de sync, loop antes de fades, FX, pan e crossfade)."""
    raw_e = engine._load_wav_cached(evt.asset_path)
    if raw_e is None or raw_e.shape[0] == 0:
        return None
    f_curve = str(getattr(evt, "fade_curve", "S_CURVE") or "S_CURVE")
    e_sig = apply_surgical_sfx_transform(
        raw_e, sample_rate=engine.sr, trim_start_ms=int(getattr(evt, "trim_start_ms", 0) or 0),
        trim_end_ms=int(getattr(evt, "trim_end_ms", 0) or 0), reverse=bool(getattr(evt, "reverse", False)),
        speed_ratio=float(getattr(evt, "speed_ratio", 1.0) or 1.0),
        pitch_semitones=float(getattr(evt, "pitch_semitones", 0.0) or 0.0), fade_in_ms=0, fade_out_ms=0, fade_curve=f_curve,
    )
    head_clip_ms = compute_event_head_clip_ms(project, evt, engine.find_word_by_id)
    if head_clip_ms > 0:
        clip_s = int(engine.sr * (head_clip_ms / 1000.0))
        e_sig = e_sig[clip_s:] if clip_s < e_sig.shape[0] else np.zeros((0, 2), dtype=np.float32)
    if e_sig.shape[0] == 0:
        return None
    target_len = max(0, int(engine.sr * ((ev_end_ms - ev_start_ms) / 1000.0)))
    if evt.loop_scene and target_len > 0 and e_sig.shape[0] < target_len:
        e_sig = render_seamless_loop(e_sig, target_len, sample_rate=engine.sr, crossfade_ms=200)
    elif target_len > 0 and e_sig.shape[0] > target_len:
        e_sig = e_sig[:target_len]
    e_sig = apply_surgical_sfx_transform(
        e_sig, sample_rate=engine.sr, trim_start_ms=0, trim_end_ms=0, reverse=False, speed_ratio=1.0,
        pitch_semitones=0.0, fade_in_ms=int(getattr(evt, "fade_in_ms", 20) or 0),
        fade_out_ms=int(getattr(evt, "fade_out_ms", 80) or 0), fade_curve=f_curve,
    )
    if getattr(evt, "fx_chain", None):
        res_ev = engine.vst_host.process_chain_with_auto_gain(e_sig, evt.fx_chain)
        e_sig = res_ev[0] if isinstance(res_ev, tuple) else res_ev
    has_pan_kf = any(
        (kf.get("target_pan") if isinstance(kf, dict) else getattr(kf, "target_pan", None)) is not None
        for kf in (getattr(evt, "automation_keyframes", None) or [])
    )
    e_sig = engine.painter.apply_spatial_preset(
        e_sig, evt.spatial_preset, 0.0 if has_pan_kf else evt.pan, evt.gain_db,
        pan_end=None if has_pan_kf else getattr(evt, "pan_end", None), skip_pan=has_pan_kf,
    )
    e_sig = engine._apply_event_elastic_automation(project, evt, e_sig, ev_start_ms, ev_end_ms)
    scene_xfade_ms = int(getattr(scene, "crossfade_ms", 1200) or 0) if scene is not None else 0
    is_bridge = bool(getattr(scene, "music_bridge", False)) if scene is not None else False
    if scene_xfade_ms > 0 and evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
        e_len, cf_len = e_sig.shape[0], max(0, int(engine.sr * (scene_xfade_ms / 1000.0)))
        if cf_len > 0 and e_len > cf_len:
            cf_in = min(cf_len, e_len // 3)
            e_sig[:cf_in] *= (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, cf_in, dtype=np.float32))))[:, None]
            if not (is_bridge and evt.layer == StemLayer.MUSIC):
                cf_out = min(cf_len, e_len // 3)
                e_sig[-cf_out:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, cf_out, dtype=np.float32))))[:, None]
    return e_sig


def process_voice_unit_signal(
    engine: Any, project: ProjectModel, line: DialogueLine, track: Optional[VoiceTrack] = None,
    trk_idx: int = 0, total_tracks: int = 1, apply_hygiene: bool = True,
) -> Optional[Tuple[np.ndarray, float, int]]:
    """Processa fala solo ou VoiceTrack retornando `(sinal, distance_pct, abs_start_samp)`."""
    if track is None:
        raw, spk, words = engine._load_wav_cached(line.audio_path or ""), line.speaker, (line.words or [])
        chain, explicit = (getattr(line, "fx_chain", None) or []), bool(getattr(line, "spatial_explicitly_set", False))
        base_preset, off_ms = line.spatial_preset, 0
    else:
        raw = engine._load_wav_cached(track.audio_file_path or getattr(track, "audio_path", None) or "")
        if raw is None and getattr(track, "unaligned_audio_path", None):
            raw = engine._load_wav_cached(str(track.unaligned_audio_path))
        spk, words = (getattr(track, "speaker", None) or line.speaker), (track.words or line.words or [])
        chain = (getattr(track, "fx_chain", None) or []) if getattr(track, "fx_explicitly_set", False) else (getattr(track, "fx_chain", None) or getattr(line, "fx_chain", None) or [])
        explicit = bool(getattr(track, "spatial_explicitly_set", False) or getattr(line, "spatial_explicitly_set", False))
        base_preset, off_ms = (track.spatial_preset or line.spatial_preset), int(getattr(track, "time_offset_ms", getattr(track, "offset_ms", 0)) or 0)
    if raw is None or raw.shape[0] == 0:
        return None
    if apply_hygiene and hasattr(engine, "_apply_line_hygiene"):
        raw = engine._apply_line_hygiene(project, line, raw, words, spk)
    if chain:
        res = engine.vst_host.process_chain_with_auto_gain(raw, chain)
        raw = res[0] if isinstance(res, tuple) else res
    cast_m = find_cast_member(project, spk)
    cast_fx = filter_cast_chain_for_line(cast_m.fx_chain if cast_m else None, chain, explicit)
    if cast_fx:
        res_c = engine.vst_host.process_chain_with_auto_gain(raw, cast_fx)
        raw = res_c[0] if isinstance(res_c, tuple) else res_c
    preset = resolve_effective_spatial_preset(base_preset, chain, cast_fx)
    d_pct = resolve_chain_distance_pct(preset, chain, cast_fx)
    eff_pan, eff_gain = resolve_hierarchical_voice_params(project, line, spk, track)
    if track is not None:
        eff_pan = resolve_chorus_track_pan(eff_pan, trk_idx, total_tracks, getattr(line, "fx_chain", None), getattr(track, "fx_chain", None))
    sig = engine.painter.apply_spatial_preset(raw, preset, eff_pan, eff_gain)
    if d_pct > 10.0:
        sig = apply_distance_air_absorption(sig, d_pct, engine.sr)
    return sig, d_pct, int(engine.sr * (max(0, line.start_ms + off_ms) / 1000.0))


def render_single_scene_buses(engine: Any, project: ProjectModel, scene: Scene, total_samples: int, signature: str) -> CachedSceneMix:
    """Renderiza uma cena no seu intervalo local com envio IR individual por fala e sidechain isolado."""
    raw_spill = getattr(scene, "spillover_tail_ms", None)
    spill_ms = 800 if raw_spill is None else int(raw_spill)
    starts_ms, ends_ms = [], []
    for ln in scene.lines:
        if getattr(ln, "muted", False):
            continue
        starts_ms.append(max(0, int(ln.start_ms))); ends_ms.append(max(0, int(ln.end_ms) + 250 + spill_ms))
        for trk in getattr(ln, "voice_tracks", []) or []:
            off = int(getattr(trk, "time_offset_ms", getattr(trk, "offset_ms", 0)) or 0)
            starts_ms.append(max(0, int(ln.start_ms) + off)); ends_ms.append(max(0, int(ln.end_ms) + max(0, off) + 250 + spill_ms))
    ev_windows = [(ev, *engine.resolve_event_timeline_window(project, ev)) for ev in getattr(scene, "scene_events", []) or [] if not ev.muted and ev.asset_path]
    for _, ev_s, ev_e in ev_windows:
        starts_ms.append(max(0, ev_s)); ends_ms.append(max(0, ev_e + 50))
    sc_s = max(0, int(engine.sr * (min(starts_ms) / 1000.0))) if starts_ms else 0
    sc_e = min(total_samples, max(sc_s + 1, int(engine.sr * (max(ends_ms) / 1000.0)) + int(engine.sr * 0.5))) if ends_ms else 0
    sc_len = max(0, sc_e - sc_s)
    if sc_len <= 0:
        z = np.zeros((0, 2), dtype=np.float32)
        return CachedSceneMix(signature=signature, start_sample=0, voice_bus=z, sfx_bus=z, amb_bus=z, music_bus=z, sfx_sidechain_bus=z)
    sc_voice_out, sc_rev_send = np.zeros((sc_len, 2), dtype=np.float32), np.zeros((sc_len, 2), dtype=np.float32)
    sc_sfx, sc_sfx_sc = np.zeros((sc_len, 2), dtype=np.float32), np.zeros((sc_len, 2), dtype=np.float32)
    sc_amb, sc_music = np.zeros((sc_len, 2), dtype=np.float32), np.zeros((sc_len, 2), dtype=np.float32)
    loc_v_start, loc_v_end = sc_len, 0
    raw_rev = getattr(scene, "reverb_wet_pct", None)
    scene_reverb_wet = 18.0 if raw_rev is None else float(raw_rev)
    is_dry_booth = str(getattr(scene, "environment_preset", "")).lower().startswith(("estúdio seco", "estudio seco"))
    for line in scene.lines:
        if getattr(line, "muted", False):
            continue
        tracks = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks:
            tracks = [t for t in tracks if t.id == getattr(line, "active_track_id", None)][:1] or tracks[:1]
        units: List[Tuple[Optional[VoiceTrack], int, int]] = [(t, i, len(tracks)) for i, t in enumerate(tracks)] if tracks else [(None, 0, 1)]
        for trk, t_idx, n_trks in units:
            res = process_voice_unit_signal(engine, project, line, trk, t_idx, n_trks, apply_hygiene=True)
            if res is None:
                continue
            sig, d_pct, abs_s = res
            loc_s = abs_s - sc_s
            n_cp = min(sc_len - loc_s, sig.shape[0]) if 0 <= loc_s < sc_len else 0
            if n_cp <= 0:
                continue
            _, wet_send, _ = compute_distance_acoustic_send(d_pct, scene_reverb_wet)
            wet_send = min(wet_send, 0.04) if is_dry_booth else wet_send
            sc_voice_out[loc_s : loc_s + n_cp] += sig[:n_cp]
            if wet_send > 1e-4:
                sc_rev_send[loc_s : loc_s + n_cp] += sig[:n_cp] * float(wet_send)
            loc_v_start, loc_v_end = min(loc_v_start, loc_s), max(loc_v_end, loc_s + n_cp)
    if loc_v_end > loc_v_start and np.any(sc_rev_send[loc_v_start:loc_v_end]):
        send_seg = sc_rev_send[loc_v_start:loc_v_end]
        peak_send = float(np.max(np.abs(send_seg)))
        if peak_send > 1e-7:
            c_ir = engine._load_wav_cached(scene.custom_ir_path) if getattr(scene, "custom_ir_path", None) else None
            c_ir = build_synthetic_scene_ir(scene.environment_preset, engine.sr) if c_ir is None else c_ir
            scale_k = max(1.0, peak_send * 8.0)
            conv_res = apply_scene_ir_convolution(send_seg / scale_k, c_ir, 1.0, sample_rate=engine.sr, tail_samples=max(0, int(engine.sr * (spill_ms / 1000.0))))
            wet_only, n_in = conv_res.copy(), min(conv_res.shape[0], send_seg.shape[0])
            wet_only[:n_in] -= send_seg[:n_in] / scale_k
            put_len = min(sc_len - loc_v_start, wet_only.shape[0])
            if put_len > 0:
                sc_voice_out[loc_v_start : loc_v_start + put_len] += wet_only[:put_len] * scale_k
    sc_voice_out = np.clip(np.nan_to_num(sc_voice_out, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)
    layer_buses: Dict[StemLayer, np.ndarray] = {StemLayer.SFX: sc_sfx, StemLayer.AMBIENCE: sc_amb, StemLayer.MUSIC: sc_music}
    max_sc_duck = 0.0
    for evt, ev_start_ms, ev_end_ms in ev_windows:
        e_sig = render_scene_event_audio(engine, project, scene, evt, ev_start_ms, ev_end_ms)
        if e_sig is None or e_sig.shape[0] == 0:
            continue
        loc_s = int(engine.sr * (ev_start_ms / 1000.0)) - sc_s
        n_cp = min(sc_len - loc_s, e_sig.shape[0]) if 0 <= loc_s < sc_len else 0
        if n_cp > 0 and evt.layer in layer_buses:
            layer_buses[evt.layer][loc_s : loc_s + n_cp] += e_sig[:n_cp]
            if evt.layer == StemLayer.SFX:
                sc_db = float(getattr(evt, "sidechain_duck_db", 0.0) or 0.0)
                if sc_db < -0.1:
                    sc_sfx_sc[loc_s : loc_s + n_cp] += e_sig[:n_cp]; max_sc_duck = min(max_sc_duck, sc_db)
    return CachedSceneMix(
        signature=signature, start_sample=sc_s, voice_bus=sc_voice_out, sfx_bus=sc_sfx,
        amb_bus=sc_amb, music_bus=sc_music, sfx_sidechain_bus=sc_sfx_sc, max_sidechain_duck_db=max_sc_duck,
    )
