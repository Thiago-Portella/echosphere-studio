# Role: service
"""Mixin de anexação de camada de voz adicional (`append_voice_layer`) em falas do roteiro."""
from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from backend.models.project import PluginInstance, ProjectModel, VoiceTrack, WordToken
from backend.services.elevenlabs.voice_layer_synth_service import synthesize_voice_layer


class VoiceLayerMixin:
    """Sintetiza ou reutiliza cache para anexar nova VoiceTrack como camada na fala."""

    def append_voice_layer(
        self,
        project: ProjectModel,
        line_id: str,
        voice_id: str,
        voice_name: str,
        speaker: Optional[str] = None,
        spatial_preset: Optional[str] = None,
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """Sintetiza uma nova voz respeitando Cache SHA-256 e anexa como nova VoiceTrack."""
        scene, line = self._find_line_and_scene(project, line_id)
        if not scene or not line:
            return {"ok": False, "spoken": "Fala não encontrada no roteiro."}

        synth, err = synthesize_voice_layer(
            self, project, scene, line, voice_id, voice_name, active_panel
        )
        if err is not None or synth is None:
            return err or {"ok": False, "spoken": "Falha ao sintetizar camada de voz."}

        effective_voice_id = synth.voice_id or voice_id
        effective_voice_name = synth.voice_name or voice_name

        track_id = f"track-{uuid.uuid4().hex[:6]}"
        if speaker and speaker.strip():
            layer_speaker = speaker.strip()
        else:
            already_has_primary = any(
                t.speaker and t.speaker.strip().upper() == line.speaker.strip().upper()
                for t in line.voice_tracks
            )
            if already_has_primary:
                short_vname = effective_voice_name.split("(")[0].split("[")[0].strip()
                layer_speaker = short_vname or f"Voz {len(line.voice_tracks) + 1}"
            else:
                layer_speaker = line.speaker

        if hasattr(line, "speakers"):
            if not any(s.strip().upper() == layer_speaker.strip().upper() for s in line.speakers):
                line.speakers.append(layer_speaker)

        spk_norm = layer_speaker.strip().upper()
        cast = project.voice_cast.get(spk_norm)
        if not cast and spk_norm:
            found_k = next((k for k in project.voice_cast if k.upper() == spk_norm), None)
            if found_k:
                cast = project.voice_cast[found_k]

        if cast:
            preset_candidate = spatial_preset or (
                cast.spatial_preset.value if hasattr(cast.spatial_preset, "value") else str(cast.spatial_preset)
            )
            pan_val = cast.pan
            gain_val = cast.gain_db
            fx_val = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]
        else:
            preset_candidate = spatial_preset or line.spatial_preset
            pan_val = line.pan
            gain_val = getattr(line, "gain_db", 0.0)
            fx_val = (
                [PluginInstance.model_validate(p.model_dump()) for p in line.fx_chain]
                if getattr(line, "fx_chain", None)
                else []
            )

        spatial_preset_val = (
            preset_candidate.value if hasattr(preset_candidate, "value") else str(preset_candidate)
        )
        track_words = [
            WordToken(
                id=f"w-{uuid.uuid4().hex[:6]}",
                text=w_txt,
                start_ms=line.start_ms + s_ms,
                end_ms=line.start_ms + e_ms,
            )
            for w_txt, s_ms, e_ms in synth.word_timings_rel_ms
        ]
        new_track = VoiceTrack(
            id=track_id,
            voice_id=effective_voice_id,
            voice_name=effective_voice_name,
            speaker=layer_speaker,
            audio_file_path=str(synth.wav_cache_path),
            cache_hash=synth.cache_hash,
            source_type="elevenlabs",
            label=f"Camada: {effective_voice_name}",
            enabled=True,
            volume=max(0.0, 10.0 ** (gain_val / 20.0)),
            pan=pan_val,
            spatial_preset=spatial_preset_val,
            time_offset_ms=0,
            duration_ms=synth.audio_duration_ms,
            words=track_words,
            fx_chain=fx_val,
            spatial_explicitly_set=False,
            fx_explicitly_set=False,
        )
        line.add_voice_track(new_track, as_layer=True)

        current_dur_ms = line.end_ms - line.start_ms
        if synth.audio_duration_ms > current_dur_ms:
            delta_ms = synth.audio_duration_ms - current_dur_ms
            line.end_ms = line.start_ms + synth.audio_duration_ms
            self._ripple_subsequent_lines(project, line.id, delta_ms)

        wav_str = str(synth.wav_cache_path)
        if wav_str in self.audio_engine._wav_ram_cache:
            del self.audio_engine._wav_ram_cache[wav_str]
        self.audio_engine._load_wav_cached(wav_str)
        self.audio_engine.invalidate_mix_cache()

        spoken = f"Camada de voz {effective_voice_name} adicionada à fala de {line.speaker}."
        self.telemetry.record_event(
            {
                "category": "VOICE_LAYER_ADDED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": line.start_ms,
                "summary": spoken,
                "details": {
                    "line_id": line.id,
                    "speaker": line.speaker,
                    "voice_id": effective_voice_id,
                    "voice_name": effective_voice_name,
                    "track_id": track_id,
                    "cache_hash": synth.cache_hash,
                    "cache_hit": synth.cache_hit,
                    "audio_duration_ms": synth.audio_duration_ms,
                    "wav_path": wav_str,
                    "total_tracks": len(line.voice_tracks),
                },
            }
        )
        return {
            "ok": True,
            "spoken": spoken,
            "line_id": line.id,
            "track_id": track_id,
            "track": new_track.model_dump(),
        }
