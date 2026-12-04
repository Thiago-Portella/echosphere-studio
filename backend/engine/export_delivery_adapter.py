# Role: adapter
"""Adaptador de gravação SoundFile, legendas e entrega Master / Cenas Separadas."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import numpy as np
import soundfile as sf

from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.export_scope_policy import compute_scene_window_ms, prepare_audio_for_rate, slugify_export_name
from backend.engine.export_types import ExportFormat, ExportOptions
from backend.models.project import DialogueLine, ProjectModel, Scene


def write_audio_file(
    file_path: Path,
    audio_data: np.ndarray,
    fmt: Union[ExportFormat, str],
    sample_rate: int,
) -> int:
    """Grava áudio em disco utilizando SoundFile com o formato e subtipo corretos."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fmt_str = fmt.value if isinstance(fmt, ExportFormat) else str(fmt).upper()
    if fmt_str in ("WAV_24", "PCM_24", "WAV"):
        sf.write(str(file_path), audio_data, sample_rate, format="WAV", subtype="PCM_24")
    elif fmt_str in ("WAV_FLOAT", "FLOAT"):
        sf.write(str(file_path), audio_data, sample_rate, format="WAV", subtype="FLOAT")
    elif fmt_str == "FLAC":
        sf.write(str(file_path), audio_data, sample_rate, format="FLAC")
    elif fmt_str == "MP3":
        sf.write(str(file_path), audio_data, sample_rate, format="MP3")
    else:
        sf.write(str(file_path), audio_data, sample_rate, format="WAV", subtype="PCM_24")
    return file_path.stat().st_size if file_path.exists() else 0


def export_scenes_separate(
    project: ProjectModel,
    audio_engine: Any,
    master_bus: np.ndarray,
    all_scenes: List[Scene],
    target_scenes: List[Scene],
    out_path: Path,
    opts: ExportOptions,
    base_sr: int,
    dsp_out: DspAnalyzer,
    write_fn: Callable[[Path, np.ndarray, Union[ExportFormat, str], int], int],
    srt_fn: Callable[[List[DialogueLine], int], str],
    vtt_fn: Callable[[List[DialogueLine], int], str],
    embed_fn: Callable[[Path, str, ProjectModel, List[Scene], int, int, int], int],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """Exporta cada cena como arquivo de áudio independente com legendas sincronizadas."""
    exported_files: List[Dict[str, Any]] = []
    exported_subs: List[Dict[str, Any]] = []
    chapters_embedded = 0
    resolve_ev = getattr(audio_engine, "resolve_event_timeline_window", None)
    for sc_idx, sc in enumerate(target_scenes, 1):
        if not sc.lines and not [e for e in (getattr(sc, "scene_events", []) or []) if not e.muted and e.asset_path]:
            continue
        sc_s_ms, sc_e_ms = compute_scene_window_ms(project, sc, resolve_ev)
        s_samp = max(0, int(base_sr * (sc_s_ms / 1000.0)))
        e_samp = min(master_bus.shape[0], int(base_sr * (sc_e_ms / 1000.0)))
        if len(all_scenes) > 1 and hasattr(audio_engine, "render_isolated_scene_master"):
            e_samp_iso = max(s_samp + 1, int(base_sr * (sc_e_ms / 1000.0)))
            sc_raw = audio_engine.render_isolated_scene_master(project, sc, s_samp, e_samp_iso)
        else:
            if e_samp <= s_samp:
                continue
            sc_raw = master_bus[s_samp:e_samp]
        if sc_raw.shape[0] == 0:
            continue
        sc_slug = f"cena_{sc_idx:02d}_{slugify_export_name(sc.title)}"
        sc_master = prepare_audio_for_rate(sc_raw, base_sr, opts.out_sr)
        norm_audio, _, final_lufs = dsp_out.normalize_lufs(
            sc_master, target_lufs=opts.target_lufs, ceiling_dbtp=opts.master_ceil_db, fs=opts.out_sr,
        )
        _, final_tp = dsp_out.measure_true_peak(norm_audio, opts.out_sr)
        sc_file = out_path / f"{sc_slug}{opts.ext}"
        size = write_fn(sc_file, norm_audio, opts.fmt_str, opts.out_sr)
        dur_ms = int((norm_audio.shape[0] / float(opts.out_sr)) * 1000.0)
        if opts.do_embed:
            chapters_embedded = max(
                chapters_embedded,
                embed_fn(sc_file, opts.fmt_str, project, [sc], opts.out_sr, sc_s_ms, dur_ms),
            )
            size = sc_file.stat().st_size if sc_file.exists() else size
        exported_files.append({
            "filename": sc_file.name, "path": str(sc_file), "type": "SCENE_MASTER", "scene_id": sc.id,
            "format": opts.fmt_str, "duration_ms": dur_ms, "lufs": final_lufs,
            "true_peak_db": final_tp, "size_bytes": size,
        })
        if opts.do_srt:
            sc_srt = out_path / f"{sc_slug}.srt"
            sc_srt.write_text(srt_fn(sc.lines, sc_s_ms), encoding="utf-8")
            exported_subs.append({"path": str(sc_srt), "format": "SRT", "scene_id": sc.id})
        if opts.do_vtt:
            sc_vtt = out_path / f"{sc_slug}.vtt"
            sc_vtt.write_text(vtt_fn(sc.lines, sc_s_ms), encoding="utf-8")
            exported_subs.append({"path": str(sc_vtt), "format": "VTT", "scene_id": sc.id})
    return exported_files, exported_subs, chapters_embedded


def export_master_stereo(
    project: ProjectModel,
    audio_engine: Any,
    master_bus: np.ndarray,
    all_scenes: List[Scene],
    target_scenes: List[Scene],
    out_path: Path,
    prefix: str,
    s_samp: int,
    e_samp: int,
    t_start_ms: int,
    t_end_ms: int,
    opts: ExportOptions,
    base_sr: int,
    dsp_out: DspAnalyzer,
    write_fn: Callable[[Path, np.ndarray, Union[ExportFormat, str], int], int],
    embed_fn: Callable[[Path, str, ProjectModel, List[Scene], int, int, int], int],
) -> Tuple[List[Dict[str, Any]], int]:
    """Exporta a faixa master estéreo consolidada com normalização e metadados."""
    if opts.scope_str == "CURRENT_SCENE" and len(all_scenes) > 1 and hasattr(audio_engine, "render_isolated_scene_master"):
        raw_slice = audio_engine.render_isolated_scene_master(
            project, target_scenes[0], s_samp, max(s_samp + 1, int(base_sr * (t_end_ms / 1000.0))),
        )
    else:
        raw_slice = master_bus[s_samp:e_samp]
    m_slice = prepare_audio_for_rate(raw_slice, base_sr, opts.out_sr)
    norm_audio, _, final_lufs = dsp_out.normalize_lufs(
        m_slice, target_lufs=opts.target_lufs, ceiling_dbtp=opts.master_ceil_db, fs=opts.out_sr,
    )
    _, final_tp = dsp_out.measure_true_peak(norm_audio, opts.out_sr)
    m_file = out_path / f"{prefix}{opts.ext}"
    size = write_fn(m_file, norm_audio, opts.fmt_str, opts.out_sr)
    dur_ms = int((norm_audio.shape[0] / float(opts.out_sr)) * 1000.0)
    chapters_embedded = 0
    if opts.do_embed:
        chapters_embedded = embed_fn(m_file, opts.fmt_str, project, target_scenes, opts.out_sr, t_start_ms, dur_ms)
        size = m_file.stat().st_size if m_file.exists() else size
    return [{
        "filename": m_file.name, "path": str(m_file), "type": "MASTER_STEREO",
        "format": opts.fmt_str, "duration_ms": dur_ms, "lufs": final_lufs,
        "true_peak_db": final_tp, "size_bytes": size,
    }], chapters_embedded


def write_consolidated_subtitles(
    project: ProjectModel,
    target_scenes: List[Scene],
    lines_for_subs: List[DialogueLine],
    out_path: Path,
    prefix: str,
    t_start_ms: int,
    opts: ExportOptions,
    srt_fn: Callable[[List[DialogueLine], int], str],
    vtt_fn: Callable[[List[DialogueLine], int], str],
    txt_fn: Callable[[ProjectModel, List[Scene], int], str],
) -> List[Dict[str, Any]]:
    """Grava arquivos `.srt`, `.vtt` e `_roteiro.txt` do escopo consolidado."""
    exported_subs: List[Dict[str, Any]] = []
    if opts.do_srt:
        srt_path = out_path / f"{prefix}.srt"
        srt_path.write_text(srt_fn(lines_for_subs, t_start_ms), encoding="utf-8")
        exported_subs.append({"path": str(srt_path), "format": "SRT"})
    if opts.do_vtt:
        vtt_path = out_path / f"{prefix}.vtt"
        vtt_path.write_text(vtt_fn(lines_for_subs, t_start_ms), encoding="utf-8")
        exported_subs.append({"path": str(vtt_path), "format": "VTT"})
    if opts.do_txt:
        txt_path = out_path / f"{prefix}_roteiro.txt"
        txt_path.write_text(txt_fn(project, target_scenes, t_start_ms), encoding="utf-8")
        exported_subs.append({"path": str(txt_path), "format": "TXT"})
    return exported_subs
