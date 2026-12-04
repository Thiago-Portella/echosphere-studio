# Role: value
from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel

from backend.models.project import SpatialPreset, StemLayer


class AnchorSfxRequest(BaseModel):
    sfx_id: Optional[str] = None
    file_path: Optional[str] = None
    custom_name: Optional[str] = None
    word_id: Optional[str] = None
    layer: StemLayer = StemLayer.SFX
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    gain_db: float = -2.0
    pan: Optional[float] = None
    offset_ms: int = 0
    entry_mode: str = "RIPPLE"  # "RIPPLE" (abre espaço na timeline) ou "OVERLAP" (sobrepõe fala anterior)
    loop_scene: Optional[bool] = None
    active_panel: str = "SCRIPT"


class SfxPreviewRequest(BaseModel):
    sfx_id: Optional[str] = None
    file_path: Optional[str] = None
    custom_name: Optional[str] = None
    active_panel: str = "SCRIPT"


class SfxRemoveRequest(BaseModel):
    word_id: Optional[str] = None
    event_id: Optional[str] = None
    scene_id: Optional[str] = None
    active_panel: str = "SCRIPT"


class SfxEventUpdateRequest(BaseModel):
    event_id: str
    gain_db: Optional[float] = None
    delta_gain_db: Optional[float] = None
    pan: Optional[float] = None
    delta_pan: Optional[float] = None
    pan_end: Optional[float] = None
    delta_pan_end: Optional[float] = None
    offset_ms: Optional[int] = None
    delta_offset_ms: Optional[int] = None
    entry_mode: Optional[str] = None
    layer: Optional[StemLayer] = None
    spatial_preset: Optional[SpatialPreset] = None
    loop_scene: Optional[bool] = None
    fade_in_ms: Optional[int] = None
    fade_out_ms: Optional[int] = None
    muted: Optional[bool] = None
    end_anchor_word_id: Optional[str] = None
    clear_end_anchor: bool = False
    auto_preview: bool = False
    active_panel: str = "SCRIPT"


class SfxGenerateRequest(BaseModel):
    prompt: str
    duration_seconds: Optional[float] = None
    prompt_influence: float = 0.3
    loop: bool = False
    layer: Optional[StemLayer] = StemLayer.SFX
    anchor_at_cursor: bool = False
    active_panel: str = "SCRIPT"


class SfxCopyRequest(BaseModel):
    word_id: Optional[str] = None
    event_id: Optional[str] = None
    scene_id: Optional[str] = None
    active_panel: str = "SCRIPT"


class SfxPasteRequest(BaseModel):
    word_id: Optional[str] = None
    scene_id: Optional[str] = None
    file_path: Optional[str] = None
    file_paths: Optional[List[str]] = None
    clipboard_text: Optional[str] = None
    auto_preview: bool = True
    active_panel: str = "SCRIPT"


class AutomationKeyframeRequest(BaseModel):
    event_id: str
    word_id: Optional[str] = None
    line_id: Optional[str] = None
    keyframe_id: Optional[str] = None
    offset_ms: int = 0
    ramp_ms: int = 1000
    curve: str = "S_CURVE"
    target_gain_db: Optional[float] = None
    target_pan: Optional[float] = None
    lowpass_hz: Optional[float] = None
    highpass_hz: Optional[float] = None
    auto_preview: bool = False
    active_panel: str = "SCRIPT"


class SpatialUpdateRequest(BaseModel):
    line_id: str
    preset: SpatialPreset
    speaker: Optional[str] = None
    stack: bool = True
    clear: bool = False
