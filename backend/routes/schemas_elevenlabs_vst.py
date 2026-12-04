# Role: value
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from backend.models.project import StemLayer


class ElevenLabsGenerateLineRequest(BaseModel):
    line_id: Optional[str] = None
    force_new_take: bool = False
    auto_play: bool = True
    active_panel: str = "SCRIPT"
    speaker: Optional[str] = None


class ElevenLabsConfigRequest(BaseModel):
    api_key: Optional[str] = None
    quality_mode: Optional[str] = None
    direction: Optional[int] = None
    active_panel: str = "SETTINGS"


class ElevenLabsCastUpdateRequest(BaseModel):
    speaker: Optional[str] = None
    character_name: Optional[str] = None
    voice_id: Optional[str] = None
    direction: Optional[int] = None
    active_panel: str = "SCRIPT"


class ElevenLabsRegenerateSegmentRequest(BaseModel):
    line_id: str
    start_word_id: str
    end_word_id: str
    force_new_take: bool = False
    speaker: Optional[str] = None
    active_panel: str = "SCRIPT"


class ElevenLabsVoicePreviewRequest(BaseModel):
    voice_id: str
    active_panel: str = "VOICE_EXPLORER"


class ElevenLabsAppendLayerRequest(BaseModel):
    line_id: str
    voice_id: str
    voice_name: str
    speaker: Optional[str] = None
    spatial_preset: Optional[str] = None
    active_panel: Optional[str] = "VOICE_EXPLORER"


class ElevenLabsVoiceDesignGenerateRequest(BaseModel):
    prompt: str
    preview_text: Optional[str] = None
    gender: Optional[str] = None
    age: Optional[str] = None
    accent: Optional[str] = None
    accent_strength: Optional[float] = None
    active_panel: str = "VOICE_DESIGN"


class ElevenLabsVoiceDesignPreviewRequest(BaseModel):
    generated_voice_id: str
    active_panel: str = "VOICE_DESIGN"


class ElevenLabsVoiceDesignSaveRequest(BaseModel):
    generated_voice_id: str
    voice_name: str
    voice_description: Optional[str] = ""
    target_speaker: Optional[str] = None
    active_panel: str = "VOICE_DESIGN"


class ElevenLabsVoiceProfileUpdateRequest(BaseModel):
    speaker: str = "NARRADOR"
    profile: Dict[str, Any] = Field(default_factory=dict)
    voice_profile: Optional[Dict[str, Any]] = None
    active_panel: str = "VOICE_EXPLORER"


class ElevenLabsCommunityPreviewRequest(BaseModel):
    voice_id: str
    preview_url: str
    voice_name: Optional[str] = ""
    active_panel: str = "COMMUNITY_VOICES"


class ElevenLabsCommunityAddRequest(BaseModel):
    public_owner_id: str
    voice_id: str
    new_name: str
    target_speaker: Optional[str] = None
    as_layer: Optional[bool] = False
    active_panel: str = "COMMUNITY_VOICES"


class ElevenLabsVoiceFavoriteToggleRequest(BaseModel):
    voice_id: str
    voice_name: Optional[str] = ""
    public_owner_id: Optional[str] = ""
    tab: str = "MY_VOICES"
    active_panel: str = "VOICE_EXPLORER"


class ElevenLabsVoiceDeleteRequest(BaseModel):
    voice_id: str
    voice_name: Optional[str] = ""
    active_panel: str = "VOICE_EXPLORER"


class VstRemovePluginRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    instance_id: Optional[str] = None
    plugin_id: Optional[str] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"


class VstClearChainRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"


class VstReorderPluginRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    instance_id: str
    direction: int = -1  # -1 = subir (antes na cadeia), +1 = descer (depois na cadeia)
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"


class VstResetParamRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    instance_id: str
    param_id: Optional[str] = None
    reset_all: bool = False
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"


class VstPresetSaveRequest(BaseModel):
    name: str
    description: str = ""
    layer: Optional[StemLayer] = StemLayer.VOICES
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    speaker: Optional[str] = None
    active_panel: str = "VST_RACK"


class VstPresetApplyRequest(BaseModel):
    preset_id: str
    layer: Optional[StemLayer] = StemLayer.VOICES
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    replace_existing: bool = True
    active_panel: str = "VST_RACK"


class VstPresetDeleteRequest(BaseModel):
    preset_id: str
    active_panel: str = "VST_RACK"


class VstBypassRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    stem: Optional[str] = None
    plugin_id: Optional[str] = None
    instance_id: Optional[str] = None
    bypassed: Optional[bool] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None


class VstProbeCompressionRequest(BaseModel):
    layer: Optional[StemLayer] = None
    stem: Optional[str] = None


class VstProbeEqSoloRequest(BaseModel):
    layer: Optional[StemLayer] = None
    stem: Optional[str] = None
    freq_hz: float = 1000.0
    q: float = 3.0


class PluginParamUpdateRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    instance_id: str
    param_id: str
    value: float
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"


class AddPluginRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    plugin_id: str
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "VST_RACK"
