# Role: entity
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_serializer, model_validator

from backend.models.schema.enums_and_plugins import (
    AcousticEventType,
    PluginInstance,
    SpatialPreset,
    StemLayer,
)


class WordToken(BaseModel):
    id: str
    text: str
    start_ms: int
    end_ms: int
    confidence: float = 1.0
    deleted: bool = False


class AcousticMarker(BaseModel):
    id: str
    event_type: AcousticEventType
    label: str
    start_ms: int
    end_ms: int
    peak_db: float = -12.0
    line_id: Optional[str] = None


class AutomationKeyframe(BaseModel):
    id: str
    anchor_word_id: Optional[str] = None
    anchor_line_id: Optional[str] = None
    offset_ms: int = 0
    ramp_ms: int = 1000
    curve: str = "S_CURVE"
    target_gain_db: Optional[float] = None
    target_pan: Optional[float] = None
    lowpass_hz: Optional[float] = None
    highpass_hz: Optional[float] = None


class AnchoredEvent(BaseModel):
    id: str
    name: str
    layer: StemLayer = StemLayer.SFX
    asset_path: str
    anchor_word_id: Optional[str] = None
    end_anchor_word_id: Optional[str] = None
    end_line_id: Optional[str] = None
    scene_id: Optional[str] = None
    offset_ms: int = 0
    sync_point_ms: int = 0
    duration_ms: int = 1500
    gain_db: float = 0.0
    pan: float = 0.0
    pan_end: Optional[float] = None
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    loop_scene: bool = False
    fade_in_ms: int = 20
    fade_out_ms: int = 80
    muted: bool = False
    entry_mode: str = "RIPPLE"
    pushed_ripple_ms: int = 0
    fx_chain: List[PluginInstance] = Field(default_factory=list)
    automation_keyframes: List[AutomationKeyframe] = Field(default_factory=list)
    trim_start_ms: int = 0
    trim_end_ms: int = 0
    pitch_semitones: float = 0.0
    speed_ratio: float = 1.0
    reverse: bool = False
    fade_curve: str = "S_CURVE"
    sidechain_duck_db: float = 0.0


class VoiceTrack(BaseModel):
    id: str
    voice_id: Optional[str] = None
    voice_name: Optional[str] = None
    speaker: Optional[str] = None
    audio_file_path: Optional[str] = None
    cache_hash: Optional[str] = None
    source_type: str = "elevenlabs"  # "elevenlabs" | "mic" | "imported" | "demo_synth"
    label: str = "Voz Principal"
    enabled: bool = True
    volume: float = 1.0  # Ganho linear (1.0 = 0 dB, 0.0 = mudo, 2.0 = +6 dB)
    pan: float = 0.0  # -1.0 (Esquerda) a +1.0 (Direita)
    spatial_preset: str = "CENTER_CLOSE"
    time_offset_ms: int = 0  # Deslocamento relativo a line.start_ms (atraso/adiantamento)
    duration_ms: int = 0
    words: List[WordToken] = Field(default_factory=list)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    fx_chain: List[PluginInstance] = Field(default_factory=list)
    spatial_explicitly_set: bool = False
    fx_explicitly_set: bool = False
    unaligned_audio_path: Optional[str] = None
    unaligned_words: List[WordToken] = Field(default_factory=list)
    unaligned_duration_ms: int = 0

    @property
    def audio_path(self) -> Optional[str]:
        return self.audio_file_path

    @audio_path.setter
    def audio_path(self, val: Optional[str]) -> None:
        self.audio_file_path = val

    @property
    def name(self) -> str:
        return self.label

    @name.setter
    def name(self, val: str) -> None:
        self.label = val

    @property
    def offset_ms(self) -> int:
        return self.time_offset_ms

    @offset_ms.setter
    def offset_ms(self, val: int) -> None:
        self.time_offset_ms = val

    @property
    def is_primary(self) -> bool:
        return self.enabled

    @property
    def gain_db(self) -> float:
        return round(20.0 * math.log10(max(self.volume, 1e-4)), 4)

    @gain_db.setter
    def gain_db(self, db_val: float) -> None:
        self.volume = max(0.0, 10.0 ** (float(db_val) / 20.0))

    @model_serializer(mode="wrap")
    def _serialize_with_gain_db(self, serializer: Any) -> Dict[str, Any]:
        d = serializer(self)
        if isinstance(d, dict):
            d["gain_db"] = round(self.gain_db, 2)
        return d

    @model_validator(mode="before")
    @classmethod
    def _normalize_paths_and_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Normaliza audio_path <-> audio_file_path
            if "audio_path" in data and "audio_file_path" not in data:
                data["audio_file_path"] = data["audio_path"]
            elif "audio_file_path" in data and "audio_path" not in data:
                data["audio_path"] = data["audio_file_path"]
            # Normaliza label <-> name
            if "name" in data and "label" not in data:
                data["label"] = data["name"]
            elif "label" in data and "name" not in data:
                data["name"] = data["label"]
            # Normaliza offset_ms <-> time_offset_ms
            if "offset_ms" in data and "time_offset_ms" not in data:
                data["time_offset_ms"] = data["offset_ms"]
            elif "time_offset_ms" in data and "offset_ms" not in data:
                data["offset_ms"] = data["time_offset_ms"]
            # Converte gain_db se volume não estiver presente
            if "gain_db" in data and "volume" not in data:
                db_val = float(data["gain_db"])
                data["volume"] = max(0.0, 10.0 ** (db_val / 20.0))
            elif "volume" in data and "gain_db" not in data:
                vol = float(data["volume"])
                data["gain_db"] = 20.0 * math.log10(max(vol, 1e-4))
            # Normaliza created_at se for int (timestamp)
            if "created_at" in data and isinstance(data["created_at"], (int, float)):
                data["created_at"] = str(data["created_at"])
        return data
