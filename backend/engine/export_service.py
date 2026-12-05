# Role: service
"""Fachada fina e orquestradora do Motor de Exportação e Masterização Final."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import numpy as np

from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.export_delivery_adapter import (
    export_master_stereo,
    export_scenes_separate,
    write_audio_file,
    write_consolidated_subtitles,
)
from backend.engine.export_scope_policy import (
    collect_project_scenes,
    normalize_export_options,
    resolve_consolidated_window,
    select_target_scenes,
    slugify_export_name as _slugify,
)
from backend.engine.export_stem_render_adapter import export_four_stems, export_isolated_characters
from backend.engine.export_types import (
    ExportDelivery,
    ExportFormat,
    ExportScope,
    LUFS_TARGET_MAP,
    LufsPreset,
)
from backend.engine.mix_anomaly_inspector_policy import apply_master_bus_stage
from backend.engine.subtitle_formatter_policy import (
    build_script_txt,
    build_subtitles_srt,
    build_subtitles_vtt,
    format_timestamp_srt,
    format_timestamp_vtt,
)
from backend.models.project import DialogueLine, ProjectModel, Scene


class ExportService:
    """
    Motor de Exportação e Masterização Final:
    - Escopos: História Inteira, Cena Atual, Todas as Cenas Separadas, Seleção Ativa.
    - Entregas: Master Mixado Estéreo, 4 Stems (Vozes, SFX, Ambiência, Música), Faixas Isoladas por Personagem.
    - Formatos de Áudio: WAV 24-bit PCM, WAV Float32, FLAC lossless, MP3 320 kbps (nativos via SoundFile).
    - Normalização LUFS e Limiter True-Peak ITU-R BS.1770-4 (-16 Podcast, -14 Streaming, -23 Broadcast, Bypass).
    - Legendas Sincronizadas (.srt e .vtt) e Roteiro Formatado (.txt).
    """

    def __init__(self, base_dir: Optional[Path] = None, sample_rate: int = 44100) -> None:
        self.base_dir = base_dir or Path(__file__).resolve().parent.parent.parent
        self.exports_dir = self.base_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.sr = sample_rate
        self.dsp = DspAnalyzer(sample_rate=sample_rate)

    def generate_subtitles_srt(self, lines: List[DialogueLine], time_offset_ms: int = 0) -> str:
        """Gera legendas sincronizadas no formato padrão SubRip (.srt)."""
        return build_subtitles_srt(lines, time_offset_ms=time_offset_ms)

    def generate_subtitles_vtt(self, lines: List[DialogueLine], time_offset_ms: int = 0) -> str:
        """Gera legendas sincronizadas no formato padrão WebVTT (.vtt)."""
        return build_subtitles_vtt(lines, time_offset_ms=time_offset_ms)

    def generate_script_txt(self, project: ProjectModel, scenes: List[Scene], time_offset_ms: int = 0) -> str:
        """Gera roteiro textual formatado com marcas de tempo e personagens (.txt)."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return build_script_txt(project, scenes, time_offset_ms=time_offset_ms, exported_at_str=stamp)

    def _write_audio_file(
        self,
        file_path: Path,
        audio_data: np.ndarray,
        fmt: Union[ExportFormat, str],
        sr: Optional[int] = None,
    ) -> int:
        """Grava áudio em disco utilizando SoundFile com o formato e subtipo corretos."""
        return write_audio_file(file_path, audio_data, fmt, sr or self.sr)

    def export_project(
        self,
        project: ProjectModel,
        audio_engine: Any,
        scope: Union[ExportScope, str] = ExportScope.ENTIRE_STORY,
        delivery: Union[ExportDelivery, str] = ExportDelivery.MASTER_STEREO,
        audio_format: Union[ExportFormat, str] = ExportFormat.WAV_24,
        lufs_preset: Union[LufsPreset, str] = LufsPreset.PODCAST_16,
        export_subtitles: bool = True,
        output_dir: Optional[Union[Path, str]] = None,
        scene_id: Optional[str] = None,
        sample_rate: Optional[int] = None,
        subtitles_srt: Optional[bool] = None,
        subtitles_vtt: Optional[bool] = None,
        subtitles_txt: Optional[bool] = None,
        embed_chapters: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Executa exportação multipista, normalização de volume e embalagem de capítulos."""
        opts = normalize_export_options(
            project, self.sr, scope, delivery, audio_format, lufs_preset,
            export_subtitles, sample_rate, subtitles_srt, subtitles_vtt, subtitles_txt, embed_chapters,
        )
        dsp_out = self.dsp if opts.out_sr == self.sr else DspAnalyzer(sample_rate=opts.out_sr)
        from backend.services.studio_pro_service import embed_broadcast_and_chapter_metadata

        proj_slug = _slugify(project.title or project.id)
        out_path = Path(output_dir).resolve() if output_dir else (self.exports_dir / proj_slug)
        out_path.mkdir(parents=True, exist_ok=True)

        all_scenes = collect_project_scenes(project)
        if not all_scenes:
            return {"ok": False, "spoken": "Projeto vazio: nenhuma cena encontrada para exportar."}
        target_scenes = select_target_scenes(project, all_scenes, opts.scope_str, scene_id)

        effective_sr = int(getattr(audio_engine, "sr", self.sr) or self.sr)
        voice_bus, bg_bus, _ = audio_engine.render_full_mix(project)
        master_bus = voice_bus + bg_bus
        if getattr(project, "master_fx_chain", None):
            res_m = audio_engine.vst_host.process_chain_with_auto_gain(master_bus, project.master_fx_chain)
            master_bus = res_m[0] if isinstance(res_m, tuple) else res_m
        master_bus = apply_master_bus_stage(
            master_bus,
            gain_db=opts.master_gain_db,
            ceiling_dbtp=opts.master_ceil_db,
            mono_check=opts.master_mono_check,
            sample_rate=effective_sr,
        )

        chapters_embedded = 0
        exported_files: List[Dict[str, Any]] = []
        exported_subs: List[Dict[str, Any]] = []

        if opts.scope_str == "ALL_SCENES_SEPARATE":
            exported_files, exported_subs, chapters_embedded = export_scenes_separate(
                project, audio_engine, master_bus, all_scenes, target_scenes, out_path,
                opts, effective_sr, dsp_out, self._write_audio_file,
                self.generate_subtitles_srt, self.generate_subtitles_vtt, embed_broadcast_and_chapter_metadata,
            )
        else:
            resolve_ev = getattr(audio_engine, "resolve_event_timeline_window", None)
            t_start_ms, t_end_ms, prefix, lines_for_subs = resolve_consolidated_window(
                project, opts.scope_str, all_scenes, target_scenes, proj_slug, resolve_ev,
            )
            s_samp = max(0, int(effective_sr * (t_start_ms / 1000.0)))
            e_samp = min(master_bus.shape[0], int(effective_sr * (t_end_ms / 1000.0)))
            if e_samp <= s_samp:
                e_samp = min(master_bus.shape[0], s_samp + effective_sr * 2)

            if opts.delivery_str in ("MASTER_STEREO", "MASTER"):
                exported_files, chapters_embedded = export_master_stereo(
                    project, audio_engine, master_bus, all_scenes, target_scenes, out_path, prefix,
                    s_samp, e_samp, t_start_ms, t_end_ms, opts, effective_sr, dsp_out,
                    self._write_audio_file, embed_broadcast_and_chapter_metadata,
                )
            elif opts.delivery_str in ("FOUR_STEMS", "STEMS"):
                exported_files = export_four_stems(
                    audio_engine, voice_bus, bg_bus, out_path, prefix, s_samp, e_samp,
                    opts, effective_sr, dsp_out, self._write_audio_file,
                    project=project, all_scenes=all_scenes, target_scenes=target_scenes, t_end_ms=t_end_ms,
                )
            elif opts.delivery_str in ("ISOLATED_CHARACTERS", "CHARACTERS"):
                exported_files = export_isolated_characters(
                    project, audio_engine, target_scenes, lines_for_subs, out_path, prefix,
                    t_start_ms, e_samp - s_samp, opts, effective_sr, dsp_out, self._write_audio_file,
                )

            exported_subs = write_consolidated_subtitles(
                project, target_scenes, lines_for_subs, out_path, prefix, t_start_ms, opts,
                self.generate_subtitles_srt, self.generate_subtitles_vtt, self.generate_script_txt,
            )

        first_lufs = exported_files[0]["lufs"] if exported_files else -16.0
        spoken = (
            f"Exportação finalizada com sucesso: {len(exported_files)} arquivos de áudio gravados em {opts.fmt_str} "
            f"({first_lufs} LUFS) na pasta {out_path.name}."
        )
        return {
            "ok": True, "export_dir": str(out_path), "scope": opts.scope_str, "delivery": opts.delivery_str,
            "format": opts.fmt_str, "lufs_preset": opts.preset_key, "chapters_count": chapters_embedded,
            "files": exported_files, "subtitles": exported_subs, "spoken": spoken,
        }


_default_export_service = ExportService()


def generate_subtitles_srt(lines_or_project: Any, time_offset_ms: int = 0) -> str:
    if isinstance(lines_or_project, ProjectModel):
        lines: List[DialogueLine] = []
        for act in lines_or_project.acts:
            for sc in act.scenes:
                lines.extend(sc.lines)
        return _default_export_service.generate_subtitles_srt(lines, time_offset_ms)
    return _default_export_service.generate_subtitles_srt(lines_or_project, time_offset_ms)


def generate_subtitles_vtt(lines_or_project: Any, time_offset_ms: int = 0) -> str:
    if isinstance(lines_or_project, ProjectModel):
        lines: List[DialogueLine] = []
        for act in lines_or_project.acts:
            for sc in act.scenes:
                lines.extend(sc.lines)
        return _default_export_service.generate_subtitles_vtt(lines, time_offset_ms)
    return _default_export_service.generate_subtitles_vtt(lines_or_project, time_offset_ms)


def generate_script_txt(project: ProjectModel, scenes: Optional[List[Scene]] = None, time_offset_ms: int = 0) -> str:
    if scenes is None:
        scenes = []
        for act in project.acts:
            scenes.extend(act.scenes)
    return _default_export_service.generate_script_txt(project, scenes, time_offset_ms)


__all__ = [
    "ExportScope",
    "ExportDelivery",
    "ExportFormat",
    "LufsPreset",
    "LUFS_TARGET_MAP",
    "ExportService",
    "_default_export_service",
    "_slugify",
    "generate_subtitles_srt",
    "generate_subtitles_vtt",
    "generate_script_txt",
    "format_timestamp_srt",
    "format_timestamp_vtt",
]
