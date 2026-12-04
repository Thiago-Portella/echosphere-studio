# Role: value
from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel

from backend.models.project import StemLayer


class ProjectCreateRequest(BaseModel):
    title: str = "Novo Projeto"


class ProjectSaveRequest(BaseModel):
    title: Optional[str] = None
    selected_scene_id: Optional[str] = None
    selected_line_id: Optional[str] = None
    selected_word_id: Optional[str] = None
    cursor_ms: Optional[int] = None


class ProjectOpenRequest(BaseModel):
    filename: Optional[str] = None
    project_id: Optional[str] = None
    title: Optional[str] = None
    target: Optional[str] = None


class AutoSaveStateSyncRequest(BaseModel):
    selected_act_id: Optional[str] = None
    selected_scene_id: Optional[str] = None
    selected_line_id: Optional[str] = None
    selected_word_id: Optional[str] = None
    cursor_ms: Optional[int] = None
    smart_ducking_announcements: Optional[bool] = None
    web_speech_fallback: Optional[bool] = None
    earcons_enabled: Optional[bool] = None
    speech_rate: Optional[float] = None
    active_panel: str = "SCRIPT"


class AutoSaveConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    interval_sec: Optional[int] = None
    mode: Optional[str] = None
    direction: Optional[int] = None
    max_backups: Optional[int] = None
    active_panel: str = "SETTINGS"


class BackupRestoreRequest(BaseModel):
    backup_id: str = "latest"
    active_panel: str = "SETTINGS"


class PublicationMetadataRequest(BaseModel):
    title: Optional[str] = None
    author: str = ""
    director: str = ""
    series: str = ""
    episode: int = 1
    year: int = 2026
    copyright: str = ""
    synopsis: str = ""
    embed_chapters: bool = True
    default_hygiene_mode: str = "SMOOTH"
    active_panel: str = "SCRIPT"


class SplitMonitoringRequest(BaseModel):
    enabled: bool
    main_device_id: Optional[int] = None
    monitor_device_id: Optional[int] = None


class EarconRequest(BaseModel):
    kind: str = "marker"


class TransportPlayRequest(BaseModel):
    cursor_ms: Optional[int] = None
    duration_ms: Optional[int] = None
    mode: str = "LINE_ONLY"
    line_id: Optional[str] = None
    word_id: Optional[str] = None
    loop: bool = False


class ExportProjectRequest(BaseModel):
    scope: str = "ENTIRE_STORY"
    delivery: str = "MASTER_STEREO"
    format: str = "WAV_24"
    sample_rate: int = 44100
    lufs_preset: str = "-16_PODCAST"
    export_subtitles: bool = True
    subtitles_srt: bool = True
    subtitles_vtt: bool = False
    subtitles_txt: bool = True
    embed_chapters: Optional[bool] = None
    output_dir: Optional[str] = None
    scene_id: Optional[str] = None
    active_panel: str = "SCRIPT"


class StemUpdateRequest(BaseModel):
    layer: StemLayer
    gain_db: Optional[float] = None
    pan: Optional[float] = None
    muted: Optional[bool] = None
    solo: Optional[bool] = None
    ducking_enabled: Optional[bool] = None
    ducking_threshold_db: Optional[float] = None
    ducking_reduction_db: Optional[float] = None
    ducking_attack_ms: Optional[float] = None
    ducking_release_ms: Optional[float] = None
    ducking_spectral: Optional[bool] = None
    coalesce_undo: bool = False


class TelemetryToggleRequest(BaseModel):
    enabled: bool
    reason: str = "Configurações do Usuário"


class BugFlagRequest(BaseModel):
    note: str
    active_panel: str = "SCRIPT"


class SimulationStepItem(BaseModel):
    action: Optional[str] = "KEY"
    step_type: Optional[str] = None
    key: Optional[str] = None
    code: Optional[str] = None
    modifiers: Optional[List[str]] = None
    ctrl: bool = False
    alt: bool = False
    shift: bool = False
    command: Optional[str] = None
    command_text: Optional[str] = None
    target_id: Optional[str] = None
    active_element_id: Optional[str] = None
    active_panel: Optional[str] = "SCRIPT"
    note: Optional[str] = None


class SimulationApiRequest(BaseModel):
    steps: List[SimulationStepItem] = []
    scenario_name: Optional[str] = "Simulação de Diagnóstico"
    record_in_flight_recorder: bool = True
