# Role: adapter
"""Adaptador de exportação de 4 Stems sincronizados e faixas isoladas por personagem."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

import numpy as np

from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.export_scope_policy import (
    collect_active_speakers,
    prepare_audio_for_rate,
    slugify_export_name,
)
from backend.engine.export_types import ExportFormat, ExportOptions
from backend.engine.scene_bus_render_service import ensure_stereo_f32, resolve_hierarchical_voice_params
from backend.engine.spatial_stack_policy import (
    filter_cast_chain_for_line,
    resolve_chorus_track_pan,
    resolve_effective_spatial_preset,
)
from backend.models.project import DialogueLine, ProjectModel, Scene


def export_four_stems(
    audio_engine: Any,
    voice_bus: np.ndarray,
    bg_bus: np.ndarray,
    out_path: Path,
    prefix: str,
    s_samp: int,
    e_samp: int,
    opts: ExportOptions,
    base_sr: int,
    dsp_out: DspAnalyzer,
    write_fn: Callable[[Path, np.ndarray, Union[ExportFormat, str], int], int],
    project: Optional[ProjectModel] = None,
    all_scenes: Optional[List[Scene]] = None,
    target_scenes: Optional[List[Scene]] = None,
    t_end_ms: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Exporta os 4 stems (Vozes, SFX, Ambiência, Música) com ganho compartilhado."""
    use_isolated = (
        opts.scope_str == "CURRENT_SCENE"
        and project is not None
        and all_scenes is not None
        and len(all_scenes) > 1
        and target_scenes
        and hasattr(audio_engine, "render_isolated_scene_buses")
    )
    if use_isolated:
        e_iso = max(s_samp + 1, int(base_sr * (t_end_ms / 1000.0))) if t_end_ms is not None else max(s_samp + 1, e_samp)
        iso_v, iso_bg, iso_s, iso_a, iso_m = audio_engine.render_isolated_scene_buses(
            project, target_scenes[0], s_samp, e_iso,
        )
        sfx_bus: Optional[np.ndarray] = iso_s
        stems_map = {
            "stem_voices": iso_v,
            "stem_sfx": iso_s,
            "stem_ambience": iso_a,
            "stem_music": iso_m,
        }
        fallback_sum_src = iso_v + iso_bg
    else:
        sfx_bus = getattr(audio_engine, "_cached_sfx_bus", None)
        amb_bus = getattr(audio_engine, "_cached_amb_bus", None)
        music_bus = getattr(audio_engine, "_cached_music_bus", None)
        stems_map = {
            "stem_voices": voice_bus[s_samp:e_samp],
            "stem_sfx": (sfx_bus if sfx_bus is not None else bg_bus)[s_samp:e_samp],
            "stem_ambience": (amb_bus if amb_bus is not None else np.zeros_like(voice_bus))[s_samp:e_samp],
            "stem_music": (music_bus if music_bus is not None else np.zeros_like(voice_bus))[s_samp:e_samp],
        }
        fallback_sum_src = voice_bus[s_samp:e_samp] + bg_bus[s_samp:e_samp]
    mg_lin = float(10.0 ** (opts.master_gain_db / 20.0))

    def _apply_stem_master_ops(arr: np.ndarray) -> np.ndarray:
        out_s = prepare_audio_for_rate(arr, base_sr, opts.out_sr) * mg_lin
        if opts.master_mono_check and out_s.size > 0:
            st = ensure_stereo_f32(out_s)
            m_ch = (0.5 * (st[:, 0] + st[:, 1])).astype(np.float32)
            out_s = np.column_stack([m_ch, m_ch]).astype(np.float32)
        return out_s

    prep_stems = {k: _apply_stem_master_ops(v) for k, v in stems_map.items()}
    # Evita somar bg_bus em dobro quando o motor mock não separa _cached_sfx_bus.
    stems_sum = (
        sum(prep_stems.values())
        if sfx_bus is not None
        else _apply_stem_master_ops(fallback_sum_src)
    )
    _, norm_delta_db, _ = dsp_out.normalize_lufs(
        stems_sum, target_lufs=opts.target_lufs, ceiling_dbtp=opts.master_ceil_db, fs=opts.out_sr,
    )
    shared_gain_lin = float(10.0 ** (norm_delta_db / 20.0))

    exported_files: List[Dict[str, Any]] = []
    for stem_name, stem_arr in prep_stems.items():
        scaled_stem = stem_arr * shared_gain_lin
        norm_stem = dsp_out.apply_true_peak_limiter(
            scaled_stem.astype(np.float32), ceiling_dbtp=opts.master_ceil_db, fs=opts.out_sr,
        )
        stem_lufs = dsp_out.measure_integrated_lufs(norm_stem, opts.out_sr)
        _, stem_tp = dsp_out.measure_true_peak(norm_stem, opts.out_sr)
        s_file = out_path / f"{prefix}_{stem_name}{opts.ext}"
        sz = write_fn(s_file, norm_stem, opts.fmt_str, opts.out_sr)
        dur_ms = int((norm_stem.shape[0] / float(opts.out_sr)) * 1000.0)
        exported_files.append({
            "filename": s_file.name, "path": str(s_file), "type": "STEM", "stem_name": stem_name,
            "format": opts.fmt_str, "duration_ms": dur_ms, "lufs": stem_lufs,
            "true_peak_db": stem_tp, "size_bytes": sz,
        })
    return exported_files


def render_isolated_character_fallback(
    project: ProjectModel,
    audio_engine: Any,
    char_name: str,
    active_lines: List[DialogueLine],
    t_start_ms: int,
    buf_len_samples: int,
    base_sr: int,
) -> np.ndarray:
    """Renderiza faixa de personagem quando o motor duck-typed não expõe render_isolated_character_bus."""
    buf = np.zeros((buf_len_samples, 2), dtype=np.float32)
    for line in active_lines:
        tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks:
            tracks = [t for t in tracks if t.id == getattr(line, "active_track_id", None)][:1] or tracks[:1]
        units = (
            [(trk, ti, len(tracks)) for ti, trk in enumerate(tracks) if (getattr(trk, "speaker", None) or line.speaker or "").strip().upper() == char_name]
            if tracks
            else ([(None, 0, 1)] if (line.speaker or "").strip().upper() == char_name else [])
        )
        for trk, ti, n_trks in units:
            path_s = (trk.audio_file_path or getattr(trk, "audio_path", None) or "") if trk else (line.audio_path or "")
            raw_a = audio_engine._load_wav_cached(path_s)
            if raw_a is None or raw_a.shape[0] == 0:
                continue
            chain = (getattr(trk, "fx_chain", None) or getattr(line, "fx_chain", None) or []) if trk else (getattr(line, "fx_chain", None) or [])
            if chain:
                r_c = audio_engine.vst_host.process_chain_with_auto_gain(raw_a, chain)
                raw_a = r_c[0] if isinstance(r_c, tuple) else r_c
            exp = (getattr(trk, "spatial_explicitly_set", False) or getattr(line, "spatial_explicitly_set", False)) if trk else getattr(line, "spatial_explicitly_set", False)
            cast_fx = filter_cast_chain_for_line(project.voice_cast[char_name].fx_chain if char_name in project.voice_cast else None, chain, exp)
            if cast_fx:
                r_cf = audio_engine.vst_host.process_chain_with_auto_gain(raw_a, cast_fx)
                raw_a = r_cf[0] if isinstance(r_cf, tuple) else r_cf
            preset = resolve_effective_spatial_preset((trk.spatial_preset or line.spatial_preset) if trk else line.spatial_preset, chain, cast_fx)
            eff_pan, eff_gain = resolve_hierarchical_voice_params(project, line, char_name, trk)
            if trk is not None:
                eff_pan = resolve_chorus_track_pan(eff_pan, ti, n_trks, getattr(line, "fx_chain", None), getattr(trk, "fx_chain", None))
            sig_st = ensure_stereo_f32(audio_engine.painter.apply_spatial_preset(raw_a, preset, eff_pan, eff_gain))
            abs_ms = max(0, line.start_ms + (int(getattr(trk, "time_offset_ms", getattr(trk, "offset_ms", 0)) or 0) if trk else 0))
            if abs_ms < t_start_ms:
                cut_s = int(base_sr * ((t_start_ms - abs_ms) / 1000.0))
                sig_st, rel_s = (sig_st[cut_s:] if cut_s < sig_st.shape[0] else np.zeros((0, 2), dtype=np.float32)), 0
            else:
                rel_s = max(0, int(base_sr * ((abs_ms - t_start_ms) / 1000.0)))
            n_c = min(buf.shape[0] - rel_s, sig_st.shape[0])
            if n_c > 0 and rel_s < buf.shape[0]:
                buf[rel_s : rel_s + n_c] += sig_st[:n_c]
    return buf


def export_isolated_characters(
    project: ProjectModel,
    audio_engine: Any,
    target_scenes: List[Scene],
    lines_for_subs: List[DialogueLine],
    out_path: Path,
    prefix: str,
    t_start_ms: int,
    buf_len_samples: int,
    opts: ExportOptions,
    base_sr: int,
    dsp_out: DspAnalyzer,
    write_fn: Callable[[Path, np.ndarray, Union[ExportFormat, str], int], int],
) -> List[Dict[str, Any]]:
    """Exporta uma faixa estéreo normalizada para cada personagem ativo no escopo."""
    active_lines, sorted_chars = collect_active_speakers(lines_for_subs)
    exported_files: List[Dict[str, Any]] = []
    for char_name in sorted_chars:
        if hasattr(audio_engine, "render_isolated_character_bus"):
            char_buf = audio_engine.render_isolated_character_bus(
                project, char_name, active_lines, target_scenes, t_start_ms, buf_len_samples,
            )
        else:
            char_buf = render_isolated_character_fallback(
                project, audio_engine, char_name, active_lines, t_start_ms, buf_len_samples, base_sr,
            )
        prep_char = prepare_audio_for_rate(char_buf, base_sr, opts.out_sr)
        norm_char, _, char_lufs = dsp_out.normalize_lufs(
            prep_char, target_lufs=opts.target_lufs, ceiling_dbtp=opts.master_ceil_db, fs=opts.out_sr,
        )
        _, char_tp = dsp_out.measure_true_peak(norm_char, opts.out_sr)
        c_file = out_path / f"{prefix}_char_{slugify_export_name(char_name)}{opts.ext}"
        sz = write_fn(c_file, norm_char, opts.fmt_str, opts.out_sr)
        dur_ms = int((norm_char.shape[0] / float(opts.out_sr)) * 1000.0)
        exported_files.append({
            "filename": c_file.name, "path": str(c_file), "type": "CHARACTER_TRACK",
            "speaker": char_name, "format": opts.fmt_str, "duration_ms": dur_ms,
            "lufs": char_lufs, "true_peak_db": char_tp, "size_bytes": sz,
        })
    return exported_files
