# Role: service
"""Mixin de serviço para importação de arquivos de áudio externos e alinhamento à timeline."""

from fractions import Fraction
import math
from pathlib import Path
import time
from typing import Any, Dict, Optional, Tuple
import uuid
import numpy as np
from scipy import signal
import soundfile as sf

from backend.engine.scene_bus_render_service import ensure_stereo_f32
from backend.models.project import DialogueLine, ProjectModel, Scene, VoiceTrack


class AudioImportMixin:
    """Importa áudios externos para `assets/audio/`, converte para estéreo e alinha tokens."""

    def _resolve_import_target_line(
        self,
        project: ProjectModel,
        line_id: Optional[str],
        scene_id: Optional[str],
        speaker: Optional[str],
    ) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[str]]:
        target_line_id = line_id or project.selected_line_id
        scene, line = self.find_line_by_id(project, target_line_id)
        if line is not None:
            return scene, line, None

        target_scene = None
        if scene_id:
            for act in project.acts:
                for sc in act.scenes:
                    if sc.id == scene_id:
                        target_scene = sc
                        break
        if not target_scene and project.acts and project.acts[0].scenes:
            target_scene = project.acts[0].scenes[0]
        if not target_scene:
            return None, None, "Nenhuma cena disponível para importar áudio."

        last_end = max((ln.end_ms for ln in target_scene.lines), default=0)
        start_ms = last_end + 300 if last_end > 0 else 0
        line = DialogueLine(
            id=f"line-{uuid.uuid4().hex[:6]}",
            speaker=speaker or "LOCUTOR",
            text="",
            start_ms=start_ms,
            end_ms=start_ms + 3000,
        )
        target_scene.lines.append(line)
        return target_scene, line, None

    def _decode_and_resample_import_audio(self, src: Path) -> np.ndarray:
        sig, in_sr = sf.read(str(src), dtype="float32", always_2d=True)
        stereo = ensure_stereo_f32(sig)
        if in_sr != self.sr and in_sr > 0 and stereo.shape[0] > 0:
            g = math.gcd(int(self.sr), int(in_sr))
            up, down = int(self.sr) // g, int(in_sr) // g
            if max(up, down) > 2048:
                frac = Fraction(int(self.sr), int(in_sr)).limit_denominator(1024)
                up, down = frac.numerator, frac.denominator
            if up != down:
                stereo = signal.resample_poly(stereo, up, down, axis=0).astype(np.float32)
        stereo = np.nan_to_num(stereo, copy=False, nan=0.0, posinf=0.98, neginf=-0.98)
        return np.clip(stereo, -0.98, 0.98).astype(np.float32)

    def import_audio_file(
        self,
        project: ProjectModel,
        whisper_service: Any,
        source_path: str,
        line_id: Optional[str] = None,
        scene_id: Optional[str] = None,
        speaker: Optional[str] = None,
        as_layer: bool = False,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Importa WAV/MP3 externo, converte para estéreo no SR do projeto e anexa `VoiceTrack`."""
        src = Path(source_path)
        if not src.exists():
            return {"ok": False, "spoken": f"Arquivo de áudio não encontrado: {source_path}"}

        _, line, err = self._resolve_import_target_line(project, line_id, scene_id, speaker)
        if line is None:
            return {"ok": False, "spoken": err or "Nenhuma cena disponível para importar áudio."}

        try:
            stereo = self._decode_and_resample_import_audio(src)
        except Exception as exc:
            return {"ok": False, "spoken": f"Erro ao decodificar áudio {src.name}: {exc}"}

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_ms = int(time.time() * 1000)
        track_id = f"track-file-{uuid.uuid4().hex[:6]}"
        dest_path = audio_dir / f"import_{line.id}_{track_id}_{timestamp_ms}.wav"
        sf.write(str(dest_path), stereo, self.sr, subtype="PCM_16")
        self._wav_ram_cache[str(dest_path)] = stereo

        dur_ms = max(200, int((stereo.shape[0] / float(self.sr)) * 1000.0))
        prefer_transcription = not bool(line.text.strip())
        aligned = whisper_service.transcribe_or_align_audio(
            audio_path=str(dest_path),
            fallback_text=line.text,
            speaker=speaker or line.speaker,
            start_ms=line.start_ms,
            line_id=line.id,
            prefer_transcription=prefer_transcription,
        )
        if aligned.text and (not line.text or line.text == "Áudio importado"):
            line.text = aligned.text

        track_words = self._build_words_preserving_anchors(
            project=project, line=line, aligned_words=aligned.words, line_start_ms=line.start_ms,
        )
        track_speaker = speaker or line.speaker
        track_label = label or (f"Camada Importada ({src.name})" if as_layer else f"Import: {src.name}")
        preset_val = line.spatial_preset.value if hasattr(line.spatial_preset, "value") else str(line.spatial_preset)

        new_track = VoiceTrack(
            id=track_id, voice_id=None, voice_name=src.stem, speaker=track_speaker,
            audio_file_path=str(dest_path), cache_hash=None, source_type="file", label=track_label,
            enabled=True, volume=1.0, pan=0.0, spatial_preset=preset_val,
            time_offset_ms=0, duration_ms=dur_ms, words=track_words,
        )
        line.add_voice_track(new_track, as_active=(not as_layer), as_layer=as_layer)
        line.generation_source = "AUDIO_IMPORT"
        if speaker:
            line.speaker = speaker

        current_dur_ms = line.end_ms - line.start_ms
        if as_layer:
            max_active_dur = max((t.duration_ms for t in line.get_enabled_tracks()), default=dur_ms)
            if max_active_dur > current_dur_ms:
                line.end_ms = line.start_ms + max_active_dur
                self._ripple_subsequent_lines(project, line.id, max_active_dur - current_dur_ms)
        else:
            line.end_ms = line.start_ms + dur_ms
            if dur_ms > current_dur_ms:
                self._ripple_subsequent_lines(project, line.id, dur_ms - current_dur_ms)

        line.acoustic_markers = []
        self.invalidate_mix_cache()
        spoken = (
            f"Camada de áudio importada com sucesso para a fala de {line.speaker}."
            if as_layer
            else f"Áudio importado com sucesso para a fala de {line.speaker}. Palavras alinhadas."
        )
        return {
            "ok": True, "spoken": spoken, "line_id": line.id, "track_id": track_id,
            "audio_path": str(dest_path), "duration_ms": dur_ms,
            "words": [w.model_dump() for w in line.words],
            "is_multi_track": line.is_multi_track, "as_layer": as_layer, "line": line.model_dump(),
        }
