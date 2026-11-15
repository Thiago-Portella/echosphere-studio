# Role: service
from __future__ import annotations

import datetime
import math
import os
import re
import unicodedata
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import numpy as np
from scipy import signal
import soundfile as sf

from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.subtitle_formatter_policy import (
    build_script_txt,
    build_subtitles_srt,
    build_subtitles_vtt,
    format_timestamp_srt,
    format_timestamp_vtt,
)
from backend.models.project import (
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)


class ExportScope(str, Enum):
    ENTIRE_STORY = "ENTIRE_STORY"
    CURRENT_SCENE = "CURRENT_SCENE"
    ALL_SCENES_SEPARATE = "ALL_SCENES_SEPARATE"
    ACTIVE_SELECTION = "ACTIVE_SELECTION"


class ExportDelivery(str, Enum):
    MASTER_STEREO = "MASTER_STEREO"
    FOUR_STEMS = "FOUR_STEMS"
    ISOLATED_CHARACTERS = "ISOLATED_CHARACTERS"


class ExportFormat(str, Enum):
    WAV_24 = "WAV_24"
    WAV_FLOAT = "WAV_FLOAT"
    FLAC = "FLAC"
    MP3 = "MP3"


class LufsPreset(str, Enum):
    PODCAST_16 = "-16_PODCAST"
    STREAMING_14 = "-14_STREAMING"
    BROADCAST_23 = "-23_BROADCAST"
    BYPASS = "BYPASS"


LUFS_TARGET_MAP = {
    LufsPreset.PODCAST_16: -16.0,
    "-16_PODCAST": -16.0,
    "-16_LUFS": -16.0,
    "-16": -16.0,
    LufsPreset.STREAMING_14: -14.0,
    "-14_STREAMING": -14.0,
    "-14_LUFS": -14.0,
    "-14": -14.0,
    LufsPreset.BROADCAST_23: -23.0,
    "-23_BROADCAST": -23.0,
    "-23_LUFS": -23.0,
    "-23": -23.0,
    LufsPreset.BYPASS: 0.0,
    "BYPASS": 0.0,
}


def _slugify(text: str) -> str:
    if not text:
        return "projeto"
    norm = unicodedata.normalize("NFKD", text)
    clean = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    clean = re.sub(r"[^a-z0-9_-]+", "_", clean).strip("_")
    return clean or "projeto"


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
        sample_rate = sr or self.sr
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
    ) -> Dict[str, Any]:
        """
        Executa a exportação completa segundo as configurações fornecidas.
        """
        scope_str = scope.value if isinstance(scope, ExportScope) else str(scope).upper()
        delivery_str = delivery.value if isinstance(delivery, ExportDelivery) else str(delivery).upper()
        fmt_str = audio_format.value if isinstance(audio_format, ExportFormat) else str(audio_format).upper()
        preset_key = lufs_preset.value if isinstance(lufs_preset, LufsPreset) else str(lufs_preset).upper()
        target_lufs = LUFS_TARGET_MAP.get(preset_key, -16.0)
        out_sr = int(sample_rate) if sample_rate and int(sample_rate) > 0 else self.sr
        dsp_out = self.dsp if out_sr == self.sr else DspAnalyzer(sample_rate=out_sr)
        do_srt = bool(export_subtitles) and (True if subtitles_srt is None else bool(subtitles_srt))
        do_vtt = bool(export_subtitles) and (True if subtitles_vtt is None else bool(subtitles_vtt))
        do_txt = bool(export_subtitles) and (True if subtitles_txt is None else bool(subtitles_txt))

        def _prep_audio(buf: np.ndarray) -> np.ndarray:
            if out_sr == self.sr or buf.size == 0:
                return buf
            g = math.gcd(out_sr, self.sr)
            return signal.resample_poly(buf, out_sr // g, self.sr // g, axis=0).astype(np.float32)

        ext = ".wav"
        if fmt_str == "FLAC":
            ext = ".flac"
        elif fmt_str == "MP3":
            ext = ".mp3"

        proj_slug = _slugify(project.title or project.id)
        if output_dir:
            out_path = Path(output_dir).resolve()
        else:
            out_path = self.exports_dir / proj_slug
        out_path.mkdir(parents=True, exist_ok=True)

        # 1. Determina as cenas e intervalo temporal baseado no escopo
        all_scenes: List[Scene] = []
        for act in project.acts:
            all_scenes.extend(act.scenes)

        if not all_scenes:
            return {"ok": False, "spoken": "Projeto vazio: nenhuma cena encontrada para exportar."}

        target_scenes: List[Scene] = []
        if scope_str == "CURRENT_SCENE":
            t_id = scene_id or project.selected_scene_id
            target_scenes = [s for s in all_scenes if s.id == t_id] or [all_scenes[0]]
        elif scope_str == "ACTIVE_SELECTION":
            # Pega as cenas que intersectam o intervalo selecionado
            sel_s = project.selection_start_ms or 0
            sel_e = project.selection_end_ms or (sel_s + 1000)
            target_scenes = [
                s for s in all_scenes
                if s.lines and (s.lines[0].start_ms <= sel_e and s.lines[-1].end_ms >= sel_s)
            ] or [all_scenes[0]]
        else:
            target_scenes = all_scenes

        # Renderiza a mixagem completa com o motor de áudio (4-level DSP)
        voice_bus, bg_bus, _ = audio_engine.render_full_mix(project)
        master_bus = voice_bus + bg_bus
        if getattr(project, "master_fx_chain", None):
            res_m = audio_engine.vst_host.process_chain_with_auto_gain(master_bus, project.master_fx_chain)
            master_bus = res_m[0] if isinstance(res_m, tuple) else res_m

        # 2. Executa exportação por escopo
        exported_files: List[Dict[str, Any]] = []
        exported_subs: List[Dict[str, Any]] = []

        if scope_str == "ALL_SCENES_SEPARATE":
            for sc_idx, sc in enumerate(target_scenes, 1):
                if not sc.lines:
                    continue
                sc_s_ms = sc.lines[0].start_ms
                sc_e_ms = sc.lines[-1].end_ms + getattr(sc, "crossfade_ms", 1200)
                s_samp = max(0, int(self.sr * (sc_s_ms / 1000.0)))
                e_samp = min(master_bus.shape[0], int(self.sr * (sc_e_ms / 1000.0)))
                if e_samp <= s_samp:
                    continue

                sc_slug = f"cena_{sc_idx:02d}_{_slugify(sc.title)}"
                sc_master = _prep_audio(master_bus[s_samp:e_samp])
                norm_audio, gain_db, final_lufs = dsp_out.normalize_lufs(
                    sc_master, target_lufs=target_lufs, ceiling_dbtp=-1.0, fs=out_sr
                )
                _, final_tp = dsp_out.measure_true_peak(norm_audio, out_sr)
                sc_file = out_path / f"{sc_slug}{ext}"
                size = self._write_audio_file(sc_file, norm_audio, fmt_str, out_sr)
                dur_ms = int((norm_audio.shape[0] / float(out_sr)) * 1000.0)

                exported_files.append({
                    "filename": sc_file.name,
                    "path": str(sc_file),
                    "type": "SCENE_MASTER",
                    "scene_id": sc.id,
                    "format": fmt_str,
                    "duration_ms": dur_ms,
                    "lufs": final_lufs,
                    "true_peak_db": final_tp,
                    "size_bytes": size,
                })

                if do_srt:
                    sc_srt = out_path / f"{sc_slug}.srt"
                    sc_srt.write_text(self.generate_subtitles_srt(sc.lines, time_offset_ms=sc_s_ms), encoding="utf-8")
                    exported_subs.append({"path": str(sc_srt), "format": "SRT", "scene_id": sc.id})
                if do_vtt:
                    sc_vtt = out_path / f"{sc_slug}.vtt"
                    sc_vtt.write_text(self.generate_subtitles_vtt(sc.lines, time_offset_ms=sc_s_ms), encoding="utf-8")
                    exported_subs.append({"path": str(sc_vtt), "format": "VTT", "scene_id": sc.id})
        else:
            # Escopo Único: ENTIRE_STORY, CURRENT_SCENE ou ACTIVE_SELECTION
            if scope_str == "CURRENT_SCENE":
                sc = target_scenes[0]
                t_start_ms = sc.lines[0].start_ms if sc.lines else 0
                t_end_ms = sc.lines[-1].end_ms if sc.lines else 1000
                prefix = f"cena_{_slugify(sc.title)}"
                lines_for_subs = sc.lines
            elif scope_str == "ACTIVE_SELECTION":
                t_start_ms = project.selection_start_ms or 0
                t_end_ms = project.selection_end_ms or (t_start_ms + 1000)
                prefix = f"selecao_{t_start_ms}_{t_end_ms}ms"
                lines_for_subs = [
                    l for sc in target_scenes for l in sc.lines
                    if l.end_ms >= t_start_ms and l.start_ms <= t_end_ms
                ]
            else:
                t_start_ms = 0
                t_end_ms = max(
                    (sc.lines[-1].end_ms for sc in all_scenes if sc.lines),
                    default=14000,
                ) + 1200
                prefix = f"master_{proj_slug}"
                lines_for_subs = [l for sc in all_scenes for l in sc.lines]

            s_samp = max(0, int(self.sr * (t_start_ms / 1000.0)))
            e_samp = min(master_bus.shape[0], int(self.sr * (t_end_ms / 1000.0)))
            if e_samp <= s_samp:
                e_samp = min(master_bus.shape[0], s_samp + self.sr * 2)

            # 2.1 Entrega MASTER_STEREO
            if delivery_str in ("MASTER_STEREO", "MASTER"):
                m_slice = _prep_audio(master_bus[s_samp:e_samp])
                norm_audio, gain_db, final_lufs = dsp_out.normalize_lufs(
                    m_slice, target_lufs=target_lufs, ceiling_dbtp=-1.0, fs=out_sr
                )
                _, final_tp = dsp_out.measure_true_peak(norm_audio, out_sr)
                m_file = out_path / f"{prefix}{ext}"
                size = self._write_audio_file(m_file, norm_audio, fmt_str, out_sr)
                dur_ms = int((norm_audio.shape[0] / float(out_sr)) * 1000.0)

                exported_files.append({
                    "filename": m_file.name,
                    "path": str(m_file),
                    "type": "MASTER_STEREO",
                    "format": fmt_str,
                    "duration_ms": dur_ms,
                    "lufs": final_lufs,
                    "true_peak_db": final_tp,
                    "size_bytes": size,
                })

            # 2.2 Entrega FOUR_STEMS
            elif delivery_str in ("FOUR_STEMS", "STEMS"):
                sfx_bus = getattr(audio_engine, "_cached_sfx_bus", None)
                amb_bus = getattr(audio_engine, "_cached_amb_bus", None)
                music_bus = getattr(audio_engine, "_cached_music_bus", None)
                stems_map = {
                    "stem_voices": voice_bus[s_samp:e_samp],
                    "stem_sfx": (sfx_bus if sfx_bus is not None else bg_bus)[s_samp:e_samp],
                    "stem_ambience": (amb_bus if amb_bus is not None else np.zeros_like(voice_bus))[s_samp:e_samp],
                    "stem_music": (music_bus if music_bus is not None else np.zeros_like(voice_bus))[s_samp:e_samp],
                }
                master_slice = _prep_audio(master_bus[s_samp:e_samp])
                _, master_gain_db, _ = dsp_out.normalize_lufs(
                    master_slice, target_lufs=target_lufs, ceiling_dbtp=-1.0, fs=out_sr
                )
                shared_gain_lin = float(10.0 ** (master_gain_db / 20.0))

                for stem_name, stem_arr in stems_map.items():
                    scaled_stem = _prep_audio(stem_arr) * shared_gain_lin
                    norm_stem = dsp_out.apply_true_peak_limiter(scaled_stem.astype(np.float32), ceiling_dbtp=-1.0, fs=out_sr)
                    stem_lufs = dsp_out.measure_integrated_lufs(norm_stem, out_sr)
                    _, stem_tp = dsp_out.measure_true_peak(norm_stem, out_sr)
                    s_file = out_path / f"{prefix}_{stem_name}{ext}"
                    sz = self._write_audio_file(s_file, norm_stem, fmt_str, out_sr)
                    dur_ms = int((norm_stem.shape[0] / float(out_sr)) * 1000.0)

                    exported_files.append({
                        "filename": s_file.name,
                        "path": str(s_file),
                        "type": "STEM",
                        "stem_name": stem_name,
                        "format": fmt_str,
                        "duration_ms": dur_ms,
                        "lufs": stem_lufs,
                        "true_peak_db": stem_tp,
                        "size_bytes": sz,
                    })

            # 2.3 Entrega ISOLATED_CHARACTERS
            elif delivery_str in ("ISOLATED_CHARACTERS", "CHARACTERS"):
                active_lines = [ln for ln in lines_for_subs if not getattr(ln, "muted", False)]
                all_chars = set()
                for line in active_lines:
                    tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
                    has_track_audio = any(t.audio_file_path or getattr(t, "audio_path", None) for t in tracks)
                    if has_track_audio:
                        for trk in tracks:
                            spk = (getattr(trk, "speaker", None) or line.speaker or "").strip().upper()
                            if spk:
                                all_chars.add(spk)
                    elif line.speaker:
                        all_chars.add(line.speaker.strip().upper())

                def _place_char_sig(buf: np.ndarray, sig: np.ndarray, abs_start_ms: int) -> None:
                    if abs_start_ms < t_start_ms:
                        cut_samp = int(self.sr * ((t_start_ms - abs_start_ms) / 1000.0))
                        sig = sig[cut_samp:] if cut_samp < sig.shape[0] else np.zeros((0, 2), dtype=np.float32)
                        rel_samp = 0
                    else:
                        rel_samp = max(0, int(self.sr * ((abs_start_ms - t_start_ms) / 1000.0)))
                    n_c = min(buf.shape[0] - rel_samp, sig.shape[0])
                    if n_c > 0 and rel_samp < buf.shape[0]:
                        buf[rel_samp : rel_samp + n_c] += sig[:n_c]

                for char_name in sorted(all_chars):
                    char_buf = np.zeros((e_samp - s_samp, 2), dtype=np.float32)
                    for line in active_lines:
                        tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
                        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks:
                            matched = [t for t in tracks if t.id == getattr(line, "active_track_id", None)]
                            tracks = matched[:1] if matched else tracks[:1]
                        if tracks:
                            for trk in tracks:
                                trk_spk = (getattr(trk, "speaker", None) or line.speaker or "").strip().upper()
                                if trk_spk != char_name:
                                    continue
                                t_audio = audio_engine._load_wav_cached(trk.audio_file_path or getattr(trk, "audio_path", None) or "")
                                if t_audio is None or t_audio.shape[0] == 0:
                                    continue
                                t_chain = getattr(trk, "fx_chain", None) or getattr(line, "fx_chain", None) or []
                                if t_chain:
                                    res_t = audio_engine.vst_host.process_chain_with_auto_gain(t_audio, t_chain)
                                    t_audio = res_t[0] if isinstance(res_t, tuple) else res_t
                                if char_name in project.voice_cast and project.voice_cast[char_name].fx_chain:
                                    res_c = audio_engine.vst_host.process_chain_with_auto_gain(t_audio, project.voice_cast[char_name].fx_chain)
                                    t_audio = res_c[0] if isinstance(res_c, tuple) else res_c
                                sig = audio_engine.painter.apply_spatial_preset(
                                    t_audio, trk.spatial_preset or line.spatial_preset, trk.pan, trk.gain_db
                                )
                                off_ms = int(getattr(trk, "time_offset_ms", getattr(trk, "offset_ms", 0)) or 0)
                                _place_char_sig(char_buf, sig, max(0, line.start_ms + off_ms))
                        elif line.speaker and line.speaker.strip().upper() == char_name:
                            l_audio = audio_engine._load_wav_cached(line.audio_path or "")
                            if l_audio is not None and l_audio.shape[0] > 0:
                                if getattr(line, "fx_chain", None):
                                    res_l = audio_engine.vst_host.process_chain_with_auto_gain(l_audio, line.fx_chain)
                                    l_audio = res_l[0] if isinstance(res_l, tuple) else res_l
                                if char_name in project.voice_cast and project.voice_cast[char_name].fx_chain:
                                    res_c = audio_engine.vst_host.process_chain_with_auto_gain(l_audio, project.voice_cast[char_name].fx_chain)
                                    l_audio = res_c[0] if isinstance(res_c, tuple) else res_c
                                sig = audio_engine.painter.apply_spatial_preset(l_audio, line.spatial_preset, line.pan, line.gain_db)
                                _place_char_sig(char_buf, sig, line.start_ms)

                    prep_char = _prep_audio(char_buf)
                    norm_char, _, char_lufs = dsp_out.normalize_lufs(
                        prep_char, target_lufs=target_lufs, ceiling_dbtp=-1.0, fs=out_sr
                    )
                    _, char_tp = dsp_out.measure_true_peak(norm_char, out_sr)
                    c_file = out_path / f"{prefix}_char_{_slugify(char_name)}{ext}"
                    sz = self._write_audio_file(c_file, norm_char, fmt_str, out_sr)
                    dur_ms = int((norm_char.shape[0] / float(out_sr)) * 1000.0)

                    exported_files.append({
                        "filename": c_file.name,
                        "path": str(c_file),
                        "type": "CHARACTER_TRACK",
                        "speaker": char_name,
                        "format": fmt_str,
                        "duration_ms": dur_ms,
                        "lufs": char_lufs,
                        "true_peak_db": char_tp,
                        "size_bytes": sz,
                    })

            # Subtítulos e Roteiro no escopo consolidado
            if do_srt:
                srt_path = out_path / f"{prefix}.srt"
                srt_path.write_text(self.generate_subtitles_srt(lines_for_subs, time_offset_ms=t_start_ms), encoding="utf-8")
                exported_subs.append({"path": str(srt_path), "format": "SRT"})
            if do_vtt:
                vtt_path = out_path / f"{prefix}.vtt"
                vtt_path.write_text(self.generate_subtitles_vtt(lines_for_subs, time_offset_ms=t_start_ms), encoding="utf-8")
                exported_subs.append({"path": str(vtt_path), "format": "VTT"})
            if do_txt:
                txt_path = out_path / f"{prefix}_roteiro.txt"
                txt_path.write_text(self.generate_script_txt(project, target_scenes, time_offset_ms=t_start_ms), encoding="utf-8")
                exported_subs.append({"path": str(txt_path), "format": "TXT"})

        first_lufs = exported_files[0]["lufs"] if exported_files else -16.0
        spoken = (
            f"Exportação finalizada com sucesso: {len(exported_files)} arquivos de áudio gravados em {fmt_str} "
            f"({first_lufs} LUFS) na pasta {out_path.name}."
        )

        return {
            "ok": True,
            "export_dir": str(out_path),
            "scope": scope_str,
            "delivery": delivery_str,
            "format": fmt_str,
            "lufs_preset": preset_key,
            "files": exported_files,
            "subtitles": exported_subs,
            "spoken": spoken,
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

