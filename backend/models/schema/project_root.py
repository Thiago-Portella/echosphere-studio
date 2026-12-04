# Role: entity
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator

from backend.models.schema.dialogue_line import DialogueLine
from backend.models.schema.enums_and_plugins import PluginInstance, SpatialPreset, StemLayer
from backend.models.schema.timeline_events import AnchoredEvent


class VoiceCastMember(BaseModel):
    speaker: str
    voice_id: str
    voice_name: str
    description: str = ""
    stability: float = 0.50
    similarity_boost: float = 0.75
    style: float = 0.35
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    pan: float = 0.0
    gain_db: float = 0.0
    fx_chain: List[PluginInstance] = Field(default_factory=list)
    voice_profile: Dict[str, Any] = Field(default_factory=dict)


class Scene(BaseModel):
    id: str
    title: str
    description: str = ""
    environment_preset: str = "Quarto Neutro"
    crossfade_ms: int = 1200
    reverb_wet_pct: float = 18.0
    custom_ir_path: Optional[str] = None
    intro_preroll_ms: int = 0
    outro_postroll_ms: int = 0
    spillover_tail_ms: int = 800
    music_bridge: bool = False
    lines: List[DialogueLine] = Field(default_factory=list)
    scene_events: List[AnchoredEvent] = Field(default_factory=list)

    @model_validator(mode="after")
    def _strip_bracket_tag_tokens_from_words(self) -> "Scene":
        reassigned: Dict[str, Optional[str]] = {}
        for ln in self.lines:
            clean_w = [
                w
                for w in ln.words
                if not (w.text.strip().startswith("[") and w.text.strip().endswith("]"))
            ]
            if len(clean_w) != len(ln.words):
                fallback_id = clean_w[0].id if clean_w else None
                for w in ln.words:
                    if w.text.strip().startswith("[") and w.text.strip().endswith("]"):
                        reassigned[w.id] = fallback_id
                ln.words = clean_w
            for trk in ln.voice_tracks:
                trk_clean = [
                    w
                    for w in trk.words
                    if not (w.text.strip().startswith("[") and w.text.strip().endswith("]"))
                ]
                if len(trk_clean) != len(trk.words):
                    trk_fallback = trk_clean[0].id if trk_clean else (clean_w[0].id if clean_w else None)
                    for tw in trk.words:
                        if (
                            tw.text.strip().startswith("[")
                            and tw.text.strip().endswith("]")
                            and tw.id not in reassigned
                        ):
                            reassigned[tw.id] = trk_fallback
                    trk.words = trk_clean
        if reassigned:
            for ev in self.scene_events:
                if ev.anchor_word_id in reassigned:
                    ev.anchor_word_id = reassigned[ev.anchor_word_id]
                if ev.end_anchor_word_id in reassigned:
                    ev.end_anchor_word_id = reassigned[ev.end_anchor_word_id]
                    if not ev.end_anchor_word_id:
                        ev.end_line_id = None
                for kf in getattr(ev, "automation_keyframes", []) or []:
                    if kf.anchor_word_id in reassigned:
                        kf.anchor_word_id = reassigned[kf.anchor_word_id]
        return self


class Act(BaseModel):
    id: str
    title: str
    scenes: List[Scene] = Field(default_factory=list)


class DuckingProfile(BaseModel):
    enabled: bool = True
    threshold_db: float = -32.0
    reduction_db: float = -12.0
    attack_ms: int = 40
    release_ms: int = 350
    spectral_voice_priority: bool = True  # Atenua prioritariamente 300Hz-3.5kHz na música


class StemBusConfig(BaseModel):
    layer: StemLayer
    name: str
    gain_db: float = 0.0
    pan: float = 0.0
    muted: bool = False
    solo: bool = False
    ducking: DuckingProfile = Field(default_factory=DuckingProfile)
    fx_chain: List[PluginInstance] = Field(default_factory=list)


class AccessibilitySettings(BaseModel):
    agent_diagnostic_enabled: bool = True
    smart_ducking_announcements: bool = True
    earcons_enabled: bool = True
    web_speech_fallback: bool = False
    speech_rate: float = 1.2
    split_monitoring_enabled: bool = False
    main_output_device: str = "Padrão do Sistema"
    monitor_output_device: str = "Padrão do Sistema (Binaural Offset)"
    elevenlabs_quality_mode: str = "DRAFT_FLASH"
    elevenlabs_api_key_configured: bool = False
    auto_save_enabled: bool = True
    auto_save_interval_sec: int = 0
    auto_save_max_backups: int = 10
    auto_room_tone_enabled: bool = True
    default_hygiene_mode: str = "SMOOTH"
    embed_chapters_on_export: bool = True
    publication_author: str = ""
    publication_director: str = ""
    publication_series: str = ""
    publication_episode: int = 1
    publication_year: int = 2026
    publication_copyright: str = ""
    publication_synopsis: str = ""
    sfx_library_folders: List[str] = Field(default_factory=list)
    vst3_folders: List[str] = Field(default_factory=lambda: [r"C:\Program Files\Common Files\VST3"])
    master_gain_db: float = 0.0
    master_ceiling_dbtp: float = -1.0
    master_mono_check: bool = False
    continuous_preroll_ms: int = 0
    pronunciation_lexicon: Dict[str, str] = Field(default_factory=dict)
    ab_slots: Dict[str, Any] = Field(default_factory=dict)


class ProjectModel(BaseModel):
    id: str = "proj-echosphere-demo"
    title: str = "O Mistério da Taverna do Corvo (História Demo)"
    sample_rate: int = 44100
    target_lufs: float = -16.0
    cursor_ms: int = 0
    is_playing: bool = False
    selected_act_id: Optional[str] = "act-1"
    selected_scene_id: Optional[str] = "scene-1"
    selected_line_id: Optional[str] = "line-1"
    selected_word_id: Optional[str] = "line-1-w-1"
    selection_start_ms: Optional[int] = None
    selection_end_ms: Optional[int] = None
    is_recording: bool = False
    recording_line_id: Optional[str] = None
    acts: List[Act] = Field(default_factory=list)
    stems: Dict[StemLayer, StemBusConfig] = Field(default_factory=dict)
    voice_cast: Dict[str, VoiceCastMember] = Field(default_factory=dict)
    settings: AccessibilitySettings = Field(default_factory=AccessibilitySettings)
    last_generated_speaker: Optional[str] = None
    master_fx_chain: List[PluginInstance] = Field(default_factory=list)
