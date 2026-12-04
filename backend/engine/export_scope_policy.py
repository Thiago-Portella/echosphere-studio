# Role: policy
"""Políticas puras de escopo, janelamento temporal, reamostragem e higienização de nomes."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Callable, List, Optional, Tuple, Union

import numpy as np
from scipy import signal

from backend.engine.export_types import (
    ExportDelivery,
    ExportFormat,
    ExportOptions,
    ExportScope,
    LUFS_TARGET_MAP,
    LufsPreset,
)
from backend.models.project import DialogueLine, ProjectModel, Scene, StemLayer


def slugify_export_name(text: str) -> str:
    """Normaliza rótulos em identificadores ASCII seguros para nomes de arquivo."""
    if not text:
        return "projeto"
    norm = unicodedata.normalize("NFKD", text)
    clean = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    clean = re.sub(r"[^a-z0-9_-]+", "_", clean).strip("_")
    return clean or "projeto"


def normalize_export_options(
    project: ProjectModel,
    base_sr: int,
    scope: Union[ExportScope, str],
    delivery: Union[ExportDelivery, str],
    audio_format: Union[ExportFormat, str],
    lufs_preset: Union[LufsPreset, str],
    export_subtitles: bool,
    sample_rate: Optional[int],
    subtitles_srt: Optional[bool],
    subtitles_vtt: Optional[bool],
    subtitles_txt: Optional[bool],
    embed_chapters: Optional[bool],
) -> ExportOptions:
    """Normaliza parâmetros de exportação com limites determinísticos de masterização."""
    scope_str = scope.value if isinstance(scope, ExportScope) else str(scope).upper()
    delivery_str = delivery.value if isinstance(delivery, ExportDelivery) else str(delivery).upper()
    fmt_str = audio_format.value if isinstance(audio_format, ExportFormat) else str(audio_format).upper()
    preset_key = lufs_preset.value if isinstance(lufs_preset, LufsPreset) else str(lufs_preset).upper()
    target_lufs = LUFS_TARGET_MAP.get(preset_key, -16.0)
    out_sr = int(sample_rate) if sample_rate and int(sample_rate) > 0 else base_sr
    raw_ceil = getattr(project.settings, "master_ceiling_dbtp", None)
    master_ceil_db = max(-6.0, min(-0.1, float(-1.0 if raw_ceil is None else raw_ceil)))
    raw_mg = getattr(project.settings, "master_gain_db", None)
    master_gain_db = max(-24.0, min(12.0, float(0.0 if raw_mg is None else raw_mg)))
    master_mono_check = bool(getattr(project.settings, "master_mono_check", False))
    do_srt = bool(export_subtitles) and (True if subtitles_srt is None else bool(subtitles_srt))
    do_vtt = bool(export_subtitles) and (True if subtitles_vtt is None else bool(subtitles_vtt))
    do_txt = bool(export_subtitles) and (True if subtitles_txt is None else bool(subtitles_txt))
    do_embed = bool(getattr(project.settings, "embed_chapters_on_export", True) if embed_chapters is None else embed_chapters)
    ext = ".flac" if fmt_str == "FLAC" else (".mp3" if fmt_str == "MP3" else ".wav")
    return ExportOptions(
        scope_str=scope_str,
        delivery_str=delivery_str,
        fmt_str=fmt_str,
        preset_key=preset_key,
        target_lufs=target_lufs,
        out_sr=out_sr,
        master_ceil_db=master_ceil_db,
        master_gain_db=master_gain_db,
        master_mono_check=master_mono_check,
        do_srt=do_srt,
        do_vtt=do_vtt,
        do_txt=do_txt,
        do_embed=do_embed,
        ext=ext,
    )


def prepare_audio_for_rate(buf: np.ndarray, src_sr: int, out_sr: int) -> np.ndarray:
    """Garante float32 finito e reamostra apenas quando o buffer e a taxa exigirem."""
    arr = np.asarray(buf, dtype=np.float32)
    if arr.size == 0:
        return arr
    finite = np.nan_to_num(arr, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32, copy=False)
    if out_sr == src_sr:
        return finite
    g = math.gcd(out_sr, src_sr)
    res = signal.resample_poly(finite, out_sr // g, src_sr // g, axis=0)
    return np.nan_to_num(res, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)


def collect_project_scenes(project: ProjectModel) -> List[Scene]:
    """Coleta todas as cenas do projeto em ordem de ato."""
    scenes: List[Scene] = []
    for act in project.acts:
        scenes.extend(act.scenes)
    return scenes


def select_target_scenes(
    project: ProjectModel,
    all_scenes: List[Scene],
    scope_str: str,
    scene_id: Optional[str],
) -> List[Scene]:
    """Seleciona o subconjunto de cenas conforme o escopo pedido."""
    if scope_str == "CURRENT_SCENE":
        t_id = scene_id or project.selected_scene_id
        return [s for s in all_scenes if s.id == t_id] or [all_scenes[0]]
    if scope_str == "ACTIVE_SELECTION":
        sel_s = project.selection_start_ms or 0
        sel_e = project.selection_end_ms or (sel_s + 1000)
        return [
            s for s in all_scenes
            if s.lines and (s.lines[0].start_ms <= sel_e and s.lines[-1].end_ms >= sel_s)
        ] or [all_scenes[0]]
    return list(all_scenes)


def compute_scene_window_ms(
    project: ProjectModel,
    sc: Scene,
    resolve_event_fn: Optional[Callable[[ProjectModel, Any], Tuple[int, int]]] = None,
) -> Tuple[int, int]:
    """Calcula a janela `[inicio_ms, fim_ms]` considerando pré-roll, spillover e eventos."""
    intro_pre = max(0, int(getattr(sc, "intro_preroll_ms", 0) or 0))
    outro_post = max(0, int(getattr(sc, "outro_postroll_ms", 0) or 0))
    raw_sp = getattr(sc, "spillover_tail_ms", None)
    spill = 800 if raw_sp is None else int(raw_sp)
    xfade = int(getattr(sc, "crossfade_ms", 1200) or 0)
    starts: List[int] = [sc.lines[0].start_ms] if sc.lines else []
    ends: List[int] = [sc.lines[-1].end_ms + max(xfade, spill)] if sc.lines else []
    for ev in getattr(sc, "scene_events", []) or []:
        if getattr(ev, "muted", False) or not getattr(ev, "asset_path", None):
            continue
        if resolve_event_fn is not None:
            es, ee = resolve_event_fn(project, ev)
        else:
            base = sc.lines[0].start_ms if sc.lines else 0
            is_bg = ev.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
            es = max(0, base + int(getattr(ev, "offset_ms", 0) or 0) - (intro_pre if is_bg else 0))
            ee = es + int(getattr(ev, "duration_ms", 1500) or 1500) + (outro_post if is_bg else 0)
        starts.append(max(0, es))
        ends.append(max(0, ee))
    return (max(0, min(starts)) if starts else 0), (max(ends) if ends else 1000)


def resolve_consolidated_window(
    project: ProjectModel,
    scope_str: str,
    all_scenes: List[Scene],
    target_scenes: List[Scene],
    proj_slug: str,
    resolve_event_fn: Optional[Callable[[ProjectModel, Any], Tuple[int, int]]] = None,
) -> Tuple[int, int, str, List[DialogueLine]]:
    """Resolve janela, prefixo de arquivo e falas para escopos consolidados."""
    if scope_str == "CURRENT_SCENE":
        sc = target_scenes[0]
        t_start_ms, t_end_ms = compute_scene_window_ms(project, sc, resolve_event_fn)
        return t_start_ms, t_end_ms, f"cena_{slugify_export_name(sc.title)}", list(sc.lines)
    if scope_str == "ACTIVE_SELECTION":
        t_start_ms = project.selection_start_ms or 0
        t_end_ms = project.selection_end_ms or (t_start_ms + 1000)
        lines = [
            ln for sc in target_scenes for ln in sc.lines
            if ln.end_ms >= t_start_ms and ln.start_ms <= t_end_ms
        ]
        return t_start_ms, t_end_ms, f"selecao_{t_start_ms}_{t_end_ms}ms", lines
    ev_max = max((compute_scene_window_ms(project, sc, resolve_event_fn)[1] for sc in all_scenes), default=14000)
    line_max = max((sc.lines[-1].end_ms for sc in all_scenes if sc.lines), default=14000) + 1200
    return 0, max(ev_max, line_max), f"master_{proj_slug}", [ln for sc in all_scenes for ln in sc.lines]


def collect_active_speakers(lines: List[DialogueLine]) -> Tuple[List[DialogueLine], List[str]]:
    """Filtra falas não mutadas e lista personagens ativos ordenados sem duplicatas."""
    active_lines = [ln for ln in lines if not getattr(ln, "muted", False)]
    all_chars = set()
    for line in active_lines:
        tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
        if any(t.audio_file_path or getattr(t, "audio_path", None) for t in tracks):
            for trk in tracks:
                spk = (getattr(trk, "speaker", None) or line.speaker or "").strip().upper()
                if spk:
                    all_chars.add(spk)
        elif line.speaker:
            all_chars.add(line.speaker.strip().upper())
    return active_lines, sorted(all_chars)
