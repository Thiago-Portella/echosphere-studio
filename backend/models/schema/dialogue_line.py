# Role: entity
from __future__ import annotations

from typing import Any, List, Optional
from pydantic import BaseModel, Field, model_validator

from backend.models.schema.dialogue_migration_policy import (
    extract_editor_comments,
    migrate_legacy_voice_track_dict,
    sync_active_track_state,
)
from backend.models.schema.dialogue_track_ops import (
    add_voice_track_to_line,
    remove_voice_track_from_line,
    set_active_track_on_line,
    toggle_track_enabled_on_line,
)
from backend.models.schema.enums_and_plugins import PluginInstance, SpatialPreset
from backend.models.schema.timeline_events import AcousticMarker, VoiceTrack, WordToken
from backend.services.speaker_detection import split_speaker_names


class DialogueLine(BaseModel):
    id: str
    speaker: str
    text: str
    audio_path: Optional[str] = None
    start_ms: int = 0
    end_ms: int = 2500
    gain_db: float = 0.0
    pan: float = 0.0
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    # Campo legado de compatibilidade para desserialização; valores != "NEUTRO"
    # migram para Audio Tags inline no texto (ex.: "[whispers] ...") e o campo volta para "NEUTRO".
    emotion_cue: str = "NEUTRO"
    stability_override: Optional[float] = None
    style_override: Optional[float] = None
    generation_source: str = "DEMO_SYNTH"
    last_char_cost: int = 0
    cache_hash: Optional[str] = None
    words: List[WordToken] = Field(default_factory=list)
    acoustic_markers: List[AcousticMarker] = Field(default_factory=list)
    is_recorded: bool = False
    take_id: Optional[str] = None

    # --- Multi-Speaker & Herança Acústica ---
    speakers: List[str] = Field(default_factory=list)
    last_generated_speaker: Optional[str] = None
    spatial_explicitly_set: bool = False
    fx_explicitly_set: bool = False
    fx_chain: List[PluginInstance] = Field(default_factory=list)

    # --- Extensão 1:N VoiceTracks ---
    voice_tracks: List[VoiceTrack] = Field(default_factory=list)
    active_track_id: Optional[str] = None
    is_multi_track: bool = False
    take_mode_explicit: Optional[str] = None
    muted: bool = False
    chorus_alignment_mode: Optional[str] = None
    custom_gap_ms: Optional[int] = None
    timing_explicitly_set: bool = False
    hygiene_mode: str = "INHERIT"
    speed_override: Optional[float] = None
    editor_notes: List[str] = Field(default_factory=list)

    @staticmethod
    def _extract_editor_comments(data: Any) -> Any:
        return extract_editor_comments(data)

    @property
    def active_take_id(self) -> Optional[str]:
        return self.active_track_id

    @active_take_id.setter
    def active_take_id(self, val: Optional[str]) -> None:
        self.active_track_id = val

    @property
    def take_mode(self) -> str:
        if self.take_mode_explicit in ("EXCLUSIVE", "TAKE_EXCLUSIVE"):
            return "EXCLUSIVE"
        return (
            "SIMULTANEOUS"
            if (self.take_mode_explicit in ("SIMULTANEOUS", "LAYERS") or self.is_multi_track)
            else "EXCLUSIVE"
        )

    @take_mode.setter
    def take_mode(self, val: str) -> None:
        self.take_mode_explicit = (
            "SIMULTANEOUS" if str(val).upper() in ("SIMULTANEOUS", "LAYERS") else "EXCLUSIVE"
        )
        self.is_multi_track = self.take_mode_explicit == "SIMULTANEOUS"

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_voice_track(cls, data: Any) -> Any:
        return migrate_legacy_voice_track_dict(data)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if name == "speaker":
            if isinstance(value, str):
                parsed = split_speaker_names(value)
                super().__setattr__(
                    "speakers",
                    parsed if parsed else ([value.strip()] if value.strip() else ["Locutor"]),
                )
        elif name == "speakers":
            if isinstance(value, list) and value:
                clean = [str(s).strip() for s in value if str(s).strip()]
                if clean:
                    super().__setattr__("speakers", clean)
                    super().__setattr__("speaker", ", ".join(clean))
        if (
            hasattr(self, "voice_tracks")
            and len(self.voice_tracks) == 1
            and len(getattr(self, "speakers", [])) <= 1
        ):
            active = self.get_active_track()
            if active:
                if name == "audio_path":
                    active.audio_file_path = value
                    active.audio_path = value
                elif name == "cache_hash":
                    active.cache_hash = value
                elif name == "words":
                    active.words = list(value) if value else []

    @model_validator(mode="after")
    def _sync_active_track_state(self) -> DialogueLine:
        return sync_active_track_state(
            self,
            raw_setattr=lambda k, v: super(DialogueLine, self).__setattr__(k, v),
        )

    def get_active_track(self) -> Optional[VoiceTrack]:
        """Retorna a faixa atualmente ativa/selecionada."""
        if not self.voice_tracks:
            return None
        for t in self.voice_tracks:
            if t.id == self.active_track_id:
                return t
        return self.voice_tracks[0]

    def get_enabled_tracks(self) -> List[VoiceTrack]:
        """Retorna todas as faixas com enabled=True."""
        return [t for t in self.voice_tracks if t.enabled]

    def add_voice_track(
        self, track: VoiceTrack, as_active: bool = True, as_layer: bool = False
    ) -> VoiceTrack:
        return add_voice_track_to_line(self, track, as_active=as_active, as_layer=as_layer)

    def remove_voice_track(self, track_id: str) -> bool:
        return remove_voice_track_from_line(self, track_id)

    def set_active_track(self, track_id: str) -> bool:
        return set_active_track_on_line(self, track_id)

    def toggle_track_enabled(self, track_id: str, enabled: Optional[bool] = None) -> bool:
        return toggle_track_enabled_on_line(self, track_id, enabled=enabled)
