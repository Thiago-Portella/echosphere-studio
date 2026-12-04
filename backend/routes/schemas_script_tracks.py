# Role: value
from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel


class CommandRequest(BaseModel):
    command: str


class ScriptPasteRequest(BaseModel):
    script_text: str
    scene_id: str = "scene-1"


class ScriptInsertLinesRequest(BaseModel):
    anchor_line_id: str
    position: str = "after"  # "after" | "before"
    script_text: str
    scene_id: Optional[str] = None
    default_speaker: Optional[str] = None
    active_panel: str = "SCRIPT"


class ScriptDeleteLinesRequest(BaseModel):
    line_ids: Optional[List[str]] = None
    line_id: Optional[str] = None
    active_panel: str = "SCRIPT"


class ScriptAdjustTimingRequest(BaseModel):
    line_id: Optional[str] = None
    delta_ms: Optional[int] = None
    abs_gap_ms: Optional[int] = None
    line_ids: Optional[List[str]] = None
    auto_preview: bool = True
    active_panel: str = "SCRIPT"


class ScriptAdjustVolumeRequest(BaseModel):
    line_id: Optional[str] = None
    word_id: Optional[str] = None
    delta_db: Optional[float] = None
    gain_db: Optional[float] = None
    speaker: Optional[str] = None
    selection_kind: str = "none"  # "none" | "words" | "lines"
    start_word_id: Optional[str] = None
    end_word_id: Optional[str] = None
    line_ids: Optional[List[str]] = None
    active_panel: str = "SCRIPT"
    auto_preview: bool = True


class ScriptRecordStartRequest(BaseModel):
    line_id: Optional[str] = None
    scene_id: Optional[str] = None
    is_overdub: bool = False
    monitor_existing: bool = True
    as_layer: bool = False
    label: Optional[str] = None


class ScriptRecordStopRequest(BaseModel):
    line_id: Optional[str] = None
    as_layer: Optional[bool] = None
    label: Optional[str] = None


class ScriptImportRequest(BaseModel):
    source_path: Optional[str] = None
    file_path: Optional[str] = None
    line_id: Optional[str] = None
    scene_id: Optional[str] = None
    speaker: Optional[str] = None
    as_layer: bool = False
    label: Optional[str] = None

    @property
    def target_file_path(self) -> str:
        return (self.source_path or self.file_path or "").strip()


ScriptImportAudioRequest = ScriptImportRequest


class ScriptSelectionRequest(BaseModel):
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None
    clear: bool = False


class AnalyzeMarkersRequest(BaseModel):
    line_id: Optional[str] = None


class BatchCleanupRequest(BaseModel):
    action: str = "attenuate_breaths"
    attenuation_db: Optional[float] = -12.0
    max_pause_ms: Optional[float] = 400.0
    line_id: Optional[str] = None


class LineHygieneRequest(BaseModel):
    line_id: Optional[str] = None
    mode: Optional[str] = None
    direction: int = 1
    apply_to_cast: bool = False
    active_panel: str = "SCRIPT"


class LineTextUpdateRequest(BaseModel):
    line_id: str
    text: Optional[str] = None
    speaker: Optional[str] = None
    synthesize_now: bool = False
    active_panel: str = "SCRIPT"
    clear_missing_editor_notes: bool = True


class LineTrackToggleRequest(BaseModel):
    line_id: str
    track_id: str
    enabled: Optional[bool] = None


class LineTrackPrimaryRequest(BaseModel):
    line_id: str
    track_id: str


class LineTrackModeRequest(BaseModel):
    line_id: str
    take_mode: Optional[str] = None
    mode: Optional[str] = None


class LineTrackGainRequest(BaseModel):
    line_id: str
    track_id: Optional[str] = None
    delta_db: Optional[float] = None
    gain_db: Optional[float] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    auto_preview: bool = False


class LineTrackPanRequest(BaseModel):
    line_id: str
    track_id: Optional[str] = None
    delta_pan: Optional[float] = None
    pan: Optional[float] = None
    speaker: Optional[str] = None
    line_ids: Optional[List[str]] = None
    spread_mode: Optional[str] = None
    auto_preview: bool = False
    update_cast: Optional[bool] = None


class LineTrackDeleteRequest(BaseModel):
    line_id: str
    track_id: str


class LineTrackPreviewRequest(BaseModel):
    line_id: str
    track_id: str


class LineChorusAlignRequest(BaseModel):
    line_id: Optional[str] = None
    technique: Optional[str] = None
    direction: int = 1
    start_word_id: Optional[str] = None
    end_word_id: Optional[str] = None
    auto_play: bool = False
    active_panel: str = "SCRIPT"


class SceneCreateRequest(BaseModel):
    title: str = "Nova Cena"
    anchor_scene_id: Optional[str] = None
    position: str = "after"  # "after" | "before"
    environment_preset: str = "Quarto Neutro"
    crossfade_ms: int = 1200
    initial_speaker: Optional[str] = None
    initial_text: Optional[str] = None
    active_panel: str = "SCRIPT"


class SceneUpdateRequest(BaseModel):
    scene_id: str
    title: Optional[str] = None
    environment_preset: Optional[str] = None
    crossfade_ms: Optional[int] = None
    reverb_wet_pct: Optional[float] = None
    spillover_tail_ms: Optional[int] = None
    intro_preroll_ms: Optional[int] = None
    outro_postroll_ms: Optional[int] = None
    custom_ir_path: Optional[str] = None
    music_bridge: Optional[bool] = None
    active_panel: str = "SCRIPT"


class SceneSplitRequest(BaseModel):
    line_id: Optional[str] = None
    new_scene_title: Optional[str] = None
    active_panel: str = "SCRIPT"


class SceneMergeRequest(BaseModel):
    scene_id: Optional[str] = None
    target_scene_id: Optional[str] = None  # padrão: próxima cena
    active_panel: str = "SCRIPT"


class SceneReorderRequest(BaseModel):
    scene_id: str
    direction: int = -1  # -1 = subir, +1 = descer
    active_panel: str = "SCRIPT"


class SceneDeleteRequest(BaseModel):
    scene_id: str
    active_panel: str = "SCRIPT"
