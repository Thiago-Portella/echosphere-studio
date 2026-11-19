# Role: controller
from __future__ import annotations

import base64
import copy
import io
import json
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportService
from backend.engine.spatial_stack_policy import (
    ACOUSTIC_PAINTER_PLUGIN_ID,
    extract_stacked_spatial_presets,
    has_stacked_acoustic_painter,
    resolve_effective_spatial_preset,
    stack_spatial_preset_on_chain,
)
from backend.models.project import (
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
)
from backend.services.agent_telemetry import (
    AgentTelemetryService,
    DiagnosticInspectionDaemon,
)
from backend.services.command_parser import NaturalCommandParser
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.project_service import ProjectStorageService
from backend.services.script_timeline_policy import (
    READONLY_CMD_ACTIONS as _READONLY_CMD_ACTIONS,
    classify_natural_command as _classify_natural_command,
    clear_dangling_event_refs as _clear_dangling_event_refs,
    compute_safe_ripple_reclaim_ms as _compute_safe_ripple_reclaim_ms,
    normalize_command_for_undo as _normalize_command_for_undo,
    relocate_or_prune_events_for_deleted_line as _relocate_or_prune_events_for_deleted_line,
    shift_line_timing as _shift_line_timing,
)
from backend.services.sfx_clipboard_service import (
    import_external_sfx_to_workspace,
    paste_from_clipboard_payload,
    serialize_sfx_clipboard,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.services.speaker_detection import collect_known_speakers, normalize_speaker_key
from backend.services.whisper_service import WhisperAlignmentService
from backend.version import APP_VERSION, get_version_info, resolve_base_dir

BASE_DIR = resolve_base_dir()

app = FastAPI(
    title="Echosphere Studio — Motor de Áudio e Porta de Observabilidade para Agentes IA",
    version=APP_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AppState:
    def __init__(self, base_dir: Path) -> None:
        self._lock = threading.RLock()
        self.base_dir = base_dir
        self.telemetry = AgentTelemetryService(base_dir)
        self.demo_gen = DemoAssetGenerator(base_dir)
        self.project_service = ProjectStorageService(base_dir, self.telemetry, self.demo_gen)
        self.project, self.current_project_path = self.project_service.restore_last_project()
        cli_debug = os.environ.get("ECHOSPHERE_DEBUG", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ) or any(arg in ("--debug", "--modo-debug", "-d") for arg in sys.argv)
        if cli_debug:
            self.project.settings.agent_diagnostic_enabled = True
            self.telemetry.set_enabled(
                True, reason="Iniciado em Modo Debug via flag de linha de comando (--debug)"
            )
        elif self.project.settings.agent_diagnostic_enabled and not self.telemetry.enabled:
            self.telemetry.set_enabled(
                True, reason="Ativado pelas configurações do projeto"
            )
        self.sfx_librarian = SfxLibrarianService(base_dir=base_dir, kv_repo=self.project_service.kv_repo)
        self.audio_engine = AudioEngine(base_dir)
        self.export_service = ExportService(base_dir=base_dir)
        self.whisper = WhisperAlignmentService()
        self.elevenlabs = ElevenLabsDialogueService(
            base_dir,
            self.audio_engine,
            self.telemetry,
            kv_repo=self.project_service.kv_repo,
        )
        self.project.settings.elevenlabs_api_key_configured = self.elevenlabs.has_api_key()
        self.elevenlabs.hydrate_project_from_cache(self.project)
        self.cmd_parser = NaturalCommandParser(
            self.audio_engine, self.sfx_librarian, self.telemetry, self.elevenlabs, app_state=self
        )
        self.available_plugins = self.audio_engine.vst_host.scan_available_plugins(
            self.project.settings.vst3_folders
        )
        # Servidor secundário de observabilidade na porta 8766
        self.diag_daemon = DiagnosticInspectionDaemon(
            self.telemetry, host="127.0.0.1", port=8766
        )
        if self.project.settings.agent_diagnostic_enabled and not os.environ.get("ECHOSPHERE_TEST_WORKER"):
            self.diag_daemon.start(
                get_project_cb=lambda: self.project,
                audio_engine=self.audio_engine,
                command_parser=self.cmd_parser,
            )
        if os.environ.get("ECHOSPHERE_SKIP_BOOT_WARMUP") == "1":
            self.audio_engine._mix_dirty = True
        else:
            self.audio_engine.render_full_mix(self.project)
        self.max_undo_depth: int = 50
        self.undo_stack, self.redo_stack = self.project_service.snapshot_repo.load_undo_redo_stacks(
            self.project.id
        )

    def _sync_undo_redo_to_sqlite(self) -> None:
        slug = (
            self.current_project_path.name.replace(".echo.json", "")
            if self.current_project_path is not None
            else ""
        )
        self.project_service.snapshot_repo.save_undo_redo_stacks(
            project_id=self.project.id,
            undo_stack=self.undo_stack,
            redo_stack=self.redo_stack,
            slug=slug,
            max_depth=self.max_undo_depth,
        )

    def push_undo(
        self,
        action_label: str,
        snapshot_override: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            if not hasattr(self, "undo_stack"):
                self.undo_stack = []
            if not hasattr(self, "redo_stack"):
                self.redo_stack = []
            saved_redo = list(self.redo_stack)
            snapshot = (
                copy.deepcopy(snapshot_override)
                if snapshot_override is not None
                else copy.deepcopy(self.project.model_dump())
            )
            self.undo_stack.append({"label": action_label, "snapshot": snapshot})
            if len(self.undo_stack) > self.max_undo_depth:
                self.undo_stack.pop(0)
            self.redo_stack.clear()
            self._sync_undo_redo_to_sqlite()
            return saved_redo

    def rollback_last_undo(
        self,
        saved_redo: Optional[List[Dict[str, Any]]] = None,
        expected_label: Optional[str] = None,
    ) -> bool:
        with self._lock:
            if not getattr(self, "undo_stack", None):
                return False
            if expected_label is not None and self.undo_stack[-1].get("label") != expected_label:
                return False
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            self._sync_undo_redo_to_sqlite()
            return True

    def _refresh_mix_on_project_load(self) -> None:
        self.audio_engine.invalidate_mix_cache()
        if (
            getattr(self.audio_engine, "_headless_test_stream_disabled", False)
            or os.environ.get("ECHOSPHERE_SKIP_BOOT_WARMUP") == "1"
        ):
            self.audio_engine._sync_line_durations_and_prevent_overlap(self.project)
        else:
            self.audio_engine.render_full_mix(self.project)

    def create_new_project(self, title: str) -> Tuple[Any, Path, str]:
        with self._lock:
            new_proj, path, spoken = self.project_service.create_new_project(
                title, current_settings=self.project.settings
            )
            self.project = new_proj
            self.current_project_path = path
            self.undo_stack.clear()
            self.redo_stack.clear()
            self._sync_undo_redo_to_sqlite()
            self._refresh_mix_on_project_load()
            return new_proj, path, spoken

    def save_project(self, title: Optional[str] = None) -> Tuple[Path, str]:
        with self._lock:
            path, spoken = self.project_service.save_project(
                self.project, target_title=title, is_auto_save=False
            )
            self.current_project_path = path
            self._sync_undo_redo_to_sqlite()
            return path, spoken

    def auto_save(self, force: bool = False, reason: str = "STATE_MUTATION") -> Optional[Path]:
        return self.project_service.auto_save(self.project, force=force, reason=reason)

    def restore_backup(
        self,
        target_backup: str = "latest",
        active_panel: str = "SETTINGS",
        push_undo: bool = True,
    ) -> Tuple[Any, Path, str]:
        with self._lock:
            saved_redo: Optional[List[Dict[str, Any]]] = None
            if push_undo:
                saved_redo = self.push_undo("Restauração de backup automático")
            try:
                restored, path, spoken = self.project_service.restore_backup(
                    self.project,
                    target_backup=target_backup,
                    current_settings=self.project.settings,
                    active_panel=active_panel,
                )
            except Exception:
                if push_undo:
                    self.rollback_last_undo(saved_redo, expected_label="Restauração de backup automático")
                raise
            self.project = restored
            self.current_project_path = path
            self._sync_undo_redo_to_sqlite()
            self.elevenlabs.hydrate_project_from_cache(self.project)
            self._refresh_mix_on_project_load()
            return restored, path, spoken

    def list_projects(self) -> List[Dict[str, Any]]:
        return self.project_service.list_projects(active_project_id=self.project.id)

    def open_project(self, target: str) -> Tuple[Any, Optional[Path], str]:
        with self._lock:
            proj, path, spoken = self.project_service.open_project(
                target, current_settings=self.project.settings
            )
            self.project = proj
            self.current_project_path = path
            if self.project.settings.agent_diagnostic_enabled and not self.telemetry.enabled:
                self.telemetry.set_enabled(True, reason="Ativado pelas configurações do projeto")
                self.diag_daemon.start(
                    get_project_cb=lambda: self.project,
                    audio_engine=self.audio_engine,
                    command_parser=self.cmd_parser,
                )
            self.undo_stack, self.redo_stack = self.project_service.snapshot_repo.load_undo_redo_stacks(
                self.project.id
            )
            self.elevenlabs.hydrate_project_from_cache(self.project)
            self._refresh_mix_on_project_load()
            return proj, path, spoken

    def close(self) -> None:
        if hasattr(self, "diag_daemon") and self.diag_daemon is not None:
            self.diag_daemon.stop()
        if hasattr(self, "audio_engine") and self.audio_engine is not None:
            self.audio_engine.close()
        if hasattr(self, "telemetry") and self.telemetry is not None:
            self.telemetry.close()


state = AppState(BASE_DIR)


# --- Modelos de Requisição ---
class CommandRequest(BaseModel):
    command: str


class ScriptPasteRequest(BaseModel):
    script_text: str
    scene_id: str = "scene-1"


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


class LineHygieneRequest(BaseModel):
    line_id: Optional[str] = None
    mode: Optional[str] = None
    direction: int = 1
    apply_to_cast: bool = False
    active_panel: str = "SCRIPT"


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


class ScriptAdjustTimingRequest(BaseModel):
    line_id: Optional[str] = None
    delta_ms: Optional[int] = None
    abs_gap_ms: Optional[int] = None
    line_ids: Optional[List[str]] = None
    auto_preview: bool = True
    active_panel: str = "SCRIPT"


class TelemetryToggleRequest(BaseModel):
    enabled: bool
    reason: str = "Configurações do Usuário"


class BugFlagRequest(BaseModel):
    note: str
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


class VstRemovePluginRequest(BaseModel):
    layer: Optional[StemLayer] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    instance_id: Optional[str] = None
    plugin_id: Optional[str] = None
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


class EarconRequest(BaseModel):
    kind: str = "marker"


class AnalyzeMarkersRequest(BaseModel):
    line_id: Optional[str] = None


class BatchCleanupRequest(BaseModel):
    action: str = "attenuate_breaths"
    attenuation_db: Optional[float] = -12.0
    max_pause_ms: Optional[float] = 400.0
    line_id: Optional[str] = None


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


class SpatialUpdateRequest(BaseModel):
    line_id: str
    preset: SpatialPreset
    speaker: Optional[str] = None
    stack: bool = True
    clear: bool = False


class TransportPlayRequest(BaseModel):
    cursor_ms: Optional[int] = None
    duration_ms: Optional[int] = None
    mode: str = "LINE_ONLY"
    line_id: Optional[str] = None
    word_id: Optional[str] = None
    loop: bool = False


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


class LineTextUpdateRequest(BaseModel):
    line_id: str
    text: Optional[str] = None
    speaker: Optional[str] = None
    synthesize_now: bool = False
    active_panel: str = "SCRIPT"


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


class SplitMonitoringRequest(BaseModel):
    enabled: bool
    main_device_id: Optional[int] = None
    monitor_device_id: Optional[int] = None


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


# --- Rotas de Áudio e Split-Monitoring (Pilar 1) ---
@app.get("/api/audio/devices")
def get_audio_devices() -> Dict[str, Any]:
    return state.audio_engine.query_audio_devices()


@app.post("/api/audio/split-monitoring")
def configure_split_monitoring(req: SplitMonitoringRequest) -> Dict[str, Any]:
    state.project.settings.split_monitoring_enabled = req.enabled
    res = state.audio_engine.set_split_monitoring(
        enabled=req.enabled,
        main_device_id=req.main_device_id,
        monitor_device_id=req.monitor_device_id,
    )
    spoken = f"Split-Monitoring {'ATIVADO' if req.enabled else 'DESATIVADO'}."
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SETTINGS",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": res,
        }
    )
    state.auto_save()
    return {
        "status": "ok",
        "split_monitoring_enabled": req.enabled,
        "main_device_id": req.main_device_id,
        "monitor_device_id": req.monitor_device_id,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.get("/api/version")
def api_get_version() -> Dict[str, Any]:
    return get_version_info()


@app.post("/api/audio/earcon")
def api_play_earcon(req: EarconRequest = EarconRequest()) -> Dict[str, Any]:
    sig = state.audio_engine.play_earcon(req.kind)
    return {"ok": True, "kind": req.kind, "samples": int(sig.shape[0])}


# --- Rotas de Gerenciamento de Projetos ---
@app.post("/api/projects/new")
def api_create_new_project(req: ProjectCreateRequest) -> Dict[str, Any]:
    new_proj, path, spoken = state.create_new_project(req.title)
    return {
        "ok": True,
        "project": new_proj.model_dump(),
        "spoken": spoken,
        "filename": path.name,
    }


@app.post("/api/projects/save")
def api_save_project(req: ProjectSaveRequest = ProjectSaveRequest()) -> Dict[str, Any]:
    if req.selected_scene_id:
        state.project.selected_scene_id = req.selected_scene_id
    if req.selected_line_id:
        state.project.selected_line_id = req.selected_line_id
    if req.selected_word_id:
        state.project.selected_word_id = req.selected_word_id
    if req.cursor_ms is not None:
        state.project.cursor_ms = req.cursor_ms
    path, spoken = state.save_project(req.title)
    return {
        "ok": True,
        "project": state.project.model_dump(),
        "spoken": spoken,
        "filename": path.name,
    }


@app.post("/api/projects/autosave-state")
def api_autosave_state_sync(req: AutoSaveStateSyncRequest = AutoSaveStateSyncRequest()) -> Dict[str, Any]:
    """Sincroniza silenciosamente cursor, seleção de fala/palavra e preferências, salvando sem poluir o Ctrl+Z."""
    settings_changed = False
    if req.selected_act_id:
        state.project.selected_act_id = req.selected_act_id
    if req.selected_scene_id:
        state.project.selected_scene_id = req.selected_scene_id
    if req.selected_line_id:
        state.project.selected_line_id = req.selected_line_id
    if req.selected_word_id:
        state.project.selected_word_id = req.selected_word_id
    if req.cursor_ms is not None:
        state.project.cursor_ms = int(req.cursor_ms)
    if req.smart_ducking_announcements is not None:
        state.project.settings.smart_ducking_announcements = bool(req.smart_ducking_announcements)
        settings_changed = True
    if req.web_speech_fallback is not None:
        state.project.settings.web_speech_fallback = bool(req.web_speech_fallback)
        settings_changed = True
    if req.earcons_enabled is not None:
        state.project.settings.earcons_enabled = bool(req.earcons_enabled)
        settings_changed = True
    if req.speech_rate is not None:
        state.project.settings.speech_rate = float(req.speech_rate)
        settings_changed = True

    reason = "SETTINGS_SYNC" if settings_changed else "CURSOR_SYNC"
    path = state.auto_save(reason=reason)
    state.telemetry.record_event(
        {
            "category": "PROJECT_AUTOSAVED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Auto-save silencioso ({reason}) para '{state.project.title}'",
            "details": {
                "project_id": state.project.id,
                "saved_to_disk": path is not None,
                "filename": path.name if path else None,
                "selected_scene_id": state.project.selected_scene_id,
                "selected_line_id": state.project.selected_line_id,
                "selected_word_id": state.project.selected_word_id,
                "cursor_ms": state.project.cursor_ms,
                "reason": reason,
            },
        }
    )
    # Silencioso no NVDA para não interromper a audição/navegação do usuário
    return {
        "ok": True,
        "saved": path is not None,
        "filename": path.name if path else None,
        "last_auto_save_at": state.project_service.last_auto_save_at,
        "auto_save_count": state.project_service.auto_save_count,
        "spoken": "",
        "project": state.project.model_dump(),
    }


@app.post("/api/projects/autosave/config")
def api_update_autosave_config(req: AutoSaveConfigRequest = AutoSaveConfigRequest()) -> Dict[str, Any]:
    state.push_undo("Alteração de modo do salvamento automático")
    res = state.project_service.update_autosave_config(
        state.project,
        enabled=req.enabled,
        interval_sec=req.interval_sec,
        mode=req.mode,
        direction=req.direction,
        max_backups=req.max_backups,
        active_panel=req.active_panel,
    )
    return {**res, "project": state.project.model_dump()}


@app.get("/api/projects/autosave/status")
def api_get_autosave_status(active_panel: str = "SETTINGS") -> Dict[str, Any]:
    res = state.project_service.get_autosave_status(state.project, active_panel=active_panel)
    return {**res, "project": state.project.model_dump()}


@app.get("/api/projects/backups")
def api_list_project_backups(active_panel: str = "SETTINGS") -> Dict[str, Any]:
    backups = state.project_service.list_backups(state.project)
    spoken = (
        f"{len(backups)} ponto(s) de restauração automáticos disponíveis para '{state.project.title}'."
        if backups
        else f"Nenhum ponto de restauração automático para '{state.project.title}'."
    )
    state.telemetry.record_event(
        {
            "category": "PROJECT_BACKUPS_LISTED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"count": len(backups), "project_id": state.project.id},
        }
    )
    return {
        "ok": True,
        "count": len(backups),
        "backups": backups,
        "project_id": state.project.id,
        "project_title": state.project.title,
        "spoken": spoken,
    }


@app.post("/api/projects/backups/restore")
def api_restore_project_backup(req: BackupRestoreRequest = BackupRestoreRequest()) -> Dict[str, Any]:
    try:
        restored, path, spoken = state.restore_backup(
            target_backup=req.backup_id,
            active_panel=req.active_panel,
        )
        return {
            "ok": True,
            "project": restored.model_dump(),
            "filename": path.name,
            "backup_id": req.backup_id,
            "spoken": spoken,
        }
    except (FileNotFoundError, ValueError) as e:
        return {
            "ok": False,
            "spoken": str(e),
            "project": state.project.model_dump(),
        }


@app.post("/api/projects/consolidate")
def api_consolidate_project_media() -> Dict[str, Any]:
    from backend.services.media_consolidator import MediaConsolidator

    saved_redo = state.push_undo("Consolidação de mídias do projeto")
    res = MediaConsolidator(state.base_dir).consolidate_project_media(state.project)
    if res.get("ok", True):
        state.audio_engine.invalidate_mix_cache()
        with _PEAKS_CACHE_LOCK:
            _PEAKS_CACHE.clear()
        state.save_project()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/projects/purge-orphans")
def api_purge_orphan_takes() -> Dict[str, Any]:
    from backend.services.media_consolidator import MediaConsolidator

    with state._lock:
        undo_copy = list(state.undo_stack)
        redo_copy = list(state.redo_stack)
    res = MediaConsolidator(state.base_dir).purge_orphan_takes(
        state.project, undo_stack=undo_copy, redo_stack=redo_copy
    )
    return {**res, "project": state.project.model_dump()}


@app.get("/api/projects")
def api_list_projects() -> Dict[str, Any]:
    projects = state.list_projects()
    return {
        "ok": True,
        "projects": projects,
        "active_project_id": state.project.id,
    }


@app.post("/api/projects/open")
def api_open_project(req: ProjectOpenRequest) -> Dict[str, Any]:
    target = req.target or req.filename or req.project_id or req.title or "demo"
    try:
        proj, path, spoken = state.open_project(target)
        return {
            "ok": True,
            "project": proj.model_dump(),
            "spoken": spoken,
            "filename": path.name if path else "demo",
        }
    except (FileNotFoundError, ValueError) as e:
        return {
            "ok": False,
            "spoken": str(e),
            "project": state.project.model_dump(),
        }
    except Exception as e:
        return {
            "ok": False,
            "spoken": f"Erro inesperado ao abrir projeto '{target}': {e}",
            "project": state.project.model_dump(),
        }


@app.post("/api/project/undo")
def api_project_undo() -> Dict[str, Any]:
    with state._lock:
        if not hasattr(state, "undo_stack") or not state.undo_stack:
            return {
                "ok": False,
                "undone_action": None,
                "spoken": "Nada para desfazer.",
                "project": state.project.model_dump(),
                "undo_count": 0,
                "redo_count": len(state.redo_stack) if hasattr(state, "redo_stack") else 0,
            }

        entry = state.undo_stack.pop()
        current_snapshot = copy.deepcopy(state.project.model_dump())
        if not hasattr(state, "redo_stack"):
            state.redo_stack = []
        state.redo_stack.append({
            "label": entry["label"],
            "snapshot": current_snapshot,
        })
        if len(state.redo_stack) > state.max_undo_depth:
            state.redo_stack.pop(0)

        state.project = ProjectModel.model_validate(entry["snapshot"])
        with _PEAKS_CACHE_LOCK:
            _PEAKS_CACHE.clear()
        state.audio_engine.invalidate_mix_cache()
        state.auto_save()
        state._sync_undo_redo_to_sqlite()
        proj_dump = state.project.model_dump()
        cursor_ms = state.project.cursor_ms
        undo_count = len(state.undo_stack)
        redo_count = len(state.redo_stack)

    spoken = f"Desfeito: {entry['label']}."
    state.telemetry.record_event(
        {
            "category": "PROJECT_UNDO",
            "source": "BACKEND",
            "active_panel": "GLOBAL",
            "cursor_ms": cursor_ms,
            "summary": spoken,
            "details": {
                "action": entry["label"],
                "undo_count": undo_count,
                "redo_count": redo_count,
            },
        }
    )
    return {
        "ok": True,
        "undone_action": entry["label"],
        "spoken": spoken,
        "project": proj_dump,
        "undo_count": undo_count,
        "redo_count": redo_count,
    }


@app.post("/api/project/redo")
def api_project_redo() -> Dict[str, Any]:
    with state._lock:
        if not hasattr(state, "redo_stack") or not state.redo_stack:
            return {
                "ok": False,
                "undone_action": None,
                "spoken": "Nada para refazer.",
                "project": state.project.model_dump(),
                "undo_count": len(state.undo_stack) if hasattr(state, "undo_stack") else 0,
                "redo_count": 0,
            }

        entry = state.redo_stack.pop()
        current_snapshot = copy.deepcopy(state.project.model_dump())
        if not hasattr(state, "undo_stack"):
            state.undo_stack = []
        state.undo_stack.append({
            "label": entry["label"],
            "snapshot": current_snapshot,
        })
        if len(state.undo_stack) > state.max_undo_depth:
            state.undo_stack.pop(0)

        state.project = ProjectModel.model_validate(entry["snapshot"])
        with _PEAKS_CACHE_LOCK:
            _PEAKS_CACHE.clear()
        state.audio_engine.invalidate_mix_cache()
        state.auto_save()
        state._sync_undo_redo_to_sqlite()
        proj_dump = state.project.model_dump()
        cursor_ms = state.project.cursor_ms
        undo_count = len(state.undo_stack)
        redo_count = len(state.redo_stack)

    spoken = f"Refeito: {entry['label']}."
    state.telemetry.record_event(
        {
            "category": "PROJECT_REDO",
            "source": "BACKEND",
            "active_panel": "GLOBAL",
            "cursor_ms": cursor_ms,
            "summary": spoken,
            "details": {
                "action": entry["label"],
                "undo_count": undo_count,
                "redo_count": redo_count,
            },
        }
    )
    return {
        "ok": True,
        "undone_action": entry["label"],
        "spoken": spoken,
        "project": proj_dump,
        "undo_count": undo_count,
        "redo_count": redo_count,
    }


@app.post("/api/mixer/stem")
def update_stem_parameters(req: StemUpdateRequest) -> Dict[str, Any]:
    bus = state.project.stems.get(req.layer)
    if not bus:
        return {"ok": False, "spoken": f"Camada {req.layer.value} não encontrada."}
    state.push_undo(f"Ajuste de mixer na camada {req.layer.value}")
    if req.gain_db is not None:
        bus.gain_db = round(max(-48.0, min(12.0, req.gain_db)), 1)
    if req.pan is not None:
        bus.pan = round(max(-1.0, min(1.0, req.pan)), 2)
    if req.muted is not None:
        bus.muted = bool(req.muted)
    if req.solo is not None:
        bus.solo = bool(req.solo)
    if req.ducking_enabled is not None:
        bus.ducking.enabled = bool(req.ducking_enabled)
    if req.ducking_threshold_db is not None:
        bus.ducking.threshold_db = round(max(-60.0, min(-3.0, float(req.ducking_threshold_db))), 1)
    if req.ducking_reduction_db is not None:
        bus.ducking.reduction_db = round(max(-36.0, min(0.0, float(req.ducking_reduction_db))), 1)
    if req.ducking_attack_ms is not None:
        bus.ducking.attack_ms = int(round(max(1.0, min(1000.0, float(req.ducking_attack_ms)))))
    if req.ducking_release_ms is not None:
        bus.ducking.release_ms = int(round(max(20.0, min(5000.0, float(req.ducking_release_ms)))))
    if req.ducking_spectral is not None:
        bus.ducking.spectral_voice_priority = bool(req.ducking_spectral)

    state.audio_engine.invalidate_mix_cache()
    pan_str = f", Pan {bus.pan:+.2f}" if bus.pan != 0.0 else ""
    flags: List[str] = []
    if bus.solo:
        flags.append("SOLO")
    if bus.muted:
        flags.append("MUDO")
    flags_str = f" [{', '.join(flags)}]" if flags else ""
    duck_detail = (
        f"ATIVADO (Redução {bus.ducking.reduction_db:+.1f} dB, Limiar {bus.ducking.threshold_db:+.1f} dB, "
        f"Ataque {bus.ducking.attack_ms:.0f}ms, Release {bus.ducking.release_ms:.0f}ms)"
        if bus.ducking.enabled
        else "DESATIVADO"
    )
    if req.muted is not None and req.gain_db is None and req.pan is None and req.solo is None:
        spoken = f"{bus.name}: {'MUDO (Silenciada)' if bus.muted else 'ATIVA (Som ligado)'}."
    elif req.solo is not None and req.gain_db is None and req.pan is None and req.muted is None:
        spoken = f"{bus.name}: {'SOLO ATIVADO' if bus.solo else 'SOLO DESATIVADO'}."
    elif any(
        x is not None
        for x in (
            req.ducking_threshold_db,
            req.ducking_reduction_db,
            req.ducking_attack_ms,
            req.ducking_release_ms,
            req.ducking_spectral,
        )
    ):
        spoken = f"Auto-Ducking em {bus.name}: {duck_detail}."
    else:
        spoken = (
            f"{bus.name}{flags_str}: {bus.gain_db:+.1f} dB{pan_str} "
            f"(Ducking {'ATIVADO' if bus.ducking.enabled else 'DESATIVADO'})."
        )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "MIXER",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": req.layer.value,
                "gain_db": bus.gain_db,
                "pan": bus.pan,
                "muted": bus.muted,
                "solo": bus.solo,
                "ducking": bus.ducking.model_dump(),
            },
        }
    )
    state.auto_save()
    return {"ok": True, "project": state.project.model_dump(), "spoken": spoken}


# --- Rotas Principais do Estúdio ---
@app.get("/api/project")
def get_project() -> Dict[str, Any]:
    return {
        "project": state.project.model_dump(),
        "available_plugins": state.available_plugins,
        "spatial_presets": [
            {"id": k.value, "label": v}
            for k, v in state.audio_engine.painter.PRESET_DESCRIPTIONS.items()
        ],
        "elevenlabs_voices": state.elevenlabs.VOICE_CATALOG,
    }


@app.get("/api/sfx/search")
def search_sfx(q: str = "", limit: int = 60) -> Dict[str, Any]:
    items = state.sfx_librarian.search(q, limit=limit)
    return {"query": q, "count": len(items), "items": items}


def _resolve_sfx_candidate(
    sfx_id: Optional[str] = None,
    file_path: Optional[str] = None,
    custom_name: Optional[str] = None,
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolve direct audio file path first, falling back to built-in/cached SFX stem ID."""
    clean_path = (file_path or "").strip()
    if clean_path:
        try:
            return state.sfx_librarian.inspect_audio_file(clean_path, custom_name=custom_name), None
        except (FileNotFoundError, ValueError, OSError) as exc:
            return None, str(exc)
    if sfx_id:
        candidate = state.sfx_librarian.get_by_id(sfx_id, analyze_if_needed=True)
        if not candidate:
            items = state.sfx_librarian.search("", limit=100)
            candidate = next((i for i in items if i["id"] == sfx_id), None)
        if candidate:
            if custom_name:
                candidate = {**candidate, "name": custom_name.strip()}
            return candidate, None
    return None, "Informe um arquivo de áudio válido ou um efeito local."


@app.post("/api/transport/play")
def transport_play(req: TransportPlayRequest) -> Dict[str, Any]:
    res = state.audio_engine.play_story_from_cursor(
        state.project,
        cursor_ms=req.cursor_ms,
        duration_ms=req.duration_ms,
        mode=req.mode,
        line_id=req.line_id,
        word_id=req.word_id,
        loop=req.loop,
    )
    res["loop"] = bool(req.loop)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": True,
            "summary": (
                f"Reprodução ({res.get('mode', req.mode)}) iniciada em {state.project.cursor_ms}ms "
                f"(palavra: '{res.get('word_text', '')}', duração: {res.get('played_duration_ms', 0)}ms)"
            ),
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


@app.post("/api/transport/stop")
def transport_stop() -> Dict[str, Any]:
    res = state.audio_engine.stop_playback(state.project)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": False,
            "summary": f"Reprodução pausada em {state.project.cursor_ms}ms",
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


@app.get("/api/transport/position")
def transport_position() -> Dict[str, Any]:
    """Consulta leve (polling) da posição real da reprodução na linha do tempo."""
    position_ms = state.audio_engine.get_playback_position_ms()
    is_playing = position_ms is not None
    state.telemetry.record_event(
        {
            "category": "TRANSPORT_POSITION_QUERY",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "is_playing": is_playing,
            "summary": f"Posição de reprodução consultada: {position_ms if is_playing else 'parado'}",
        }
    )
    return {"is_playing": is_playing, "position_ms": position_ms}


@app.post("/api/sfx/preview")
def preview_sfx_isolated(req: SfxPreviewRequest) -> Dict[str, Any]:
    candidate, err_msg = _resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    res = state.audio_engine.preview_sfx_isolated(candidate)
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Preview isolado do efeito {candidate['name']}",
            "details": res,
        }
    )
    return res


@app.post("/api/sfx/audition")
def audition_sfx_in_place(req: AnchorSfxRequest) -> Dict[str, Any]:
    candidate, err_msg = _resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    res = state.audio_engine.render_audition_in_place(
        state.project,
        candidate,
        req.word_id,
        offset_ms=req.offset_ms,
        layer=req.layer,
        spatial_preset=req.spatial_preset,
        gain_db=req.gain_db,
    )
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Audition in Place executado para {candidate['name']}",
            "details": res,
        }
    )
    return res


@app.post("/api/sfx/anchor")
def anchor_sfx(req: AnchorSfxRequest) -> Dict[str, Any]:
    candidate, err_msg = _resolve_sfx_candidate(req.sfx_id, req.file_path, req.custom_name)
    if not candidate:
        return {"ok": False, "spoken": err_msg or "Efeito sonoro não encontrado."}
    state.push_undo("Ancoragem de efeito sonoro")
    evt = state.audio_engine.anchor_sfx_to_word(
        state.project,
        candidate,
        word_id=req.word_id,
        layer=req.layer,
        spatial_preset=req.spatial_preset,
        gain_db=req.gain_db,
        offset_ms=req.offset_ms,
        entry_mode=req.entry_mode,
        loop_scene=req.loop_scene,
    )
    if req.pan is not None:
        evt.pan = round(max(-1.0, min(1.0, float(req.pan))), 2)
    _, _, word = state.audio_engine.find_word_by_id(state.project, req.word_id or state.project.selected_word_id)
    word_text = word.text if word else "início da cena"
    if evt.offset_ms < 0:
        pre_s = abs(evt.offset_ms) / 1000.0
        mode_desc = (
            f"abrindo {pre_s:.1f}s de espaço com Ripple"
            if evt.entry_mode != "OVERLAP"
            else "sobrepondo fala anterior"
        )
        spoken = (
            f"'{evt.name}' ancorado na palavra '{word_text}' iniciando {pre_s:.1f}s antes ({mode_desc})."
        )
    elif evt.offset_ms > 0:
        post_s = evt.offset_ms / 1000.0
        spoken = f"'{evt.name}' ancorado na palavra '{word_text}' iniciando {post_s:.1f}s depois."
    elif evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
        spoken = f"'{evt.name}' ancorado na palavra '{word_text}' em loop até o fim da cena."
    else:
        spoken = (
            f"Efeito '{candidate['name']}' ancorado na palavra '{word_text}' "
            f"(Sync Point de impacto alinhado em {candidate['sync_point_ms']} ms)."
        )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": req.active_panel or "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": evt.model_dump(),
        }
    )
    state.auto_save()
    return {"ok": True, "event": evt.model_dump(), "project": state.project.model_dump(), "spoken": spoken}


@app.post("/api/sfx/remove")
def remove_anchored_sfx(req: SfxRemoveRequest = SfxRemoveRequest()) -> Dict[str, Any]:
    target_word_id = req.word_id or state.project.selected_word_id
    target_event_id = req.event_id
    target_scene_id = req.scene_id or state.project.selected_scene_id

    sc_found, ln_found, word_obj = (
        state.audio_engine.find_word_by_id(state.project, target_word_id)
        if target_word_id
        else (None, None, None)
    )
    word_text = word_obj.text if word_obj else ""

    target_scene = sc_found
    if target_scene is None and target_scene_id:
        for act in state.project.acts:
            for sc in act.scenes:
                if sc.id == target_scene_id:
                    target_scene = sc
                    break
            if target_scene:
                break
    if target_scene is None and state.project.acts and state.project.acts[0].scenes:
        target_scene = state.project.acts[0].scenes[0]

    if target_scene is None:
        return {
            "ok": False,
            "removed_count": 0,
            "spoken": "Nenhuma cena ativa encontrada.",
            "project": state.project.model_dump(),
        }

    matching_events = []
    if target_event_id:
        matching_events = [e for e in target_scene.scene_events if e.id == target_event_id]
        if not matching_events:
            for act in state.project.acts:
                for sc in act.scenes:
                    found_ev = [e for e in sc.scene_events if e.id == target_event_id]
                    if found_ev:
                        target_scene = sc
                        matching_events = found_ev
                        break
                if matching_events:
                    break
        if matching_events:
            if matching_events[0].anchor_word_id:
                _, _, w_ev = state.audio_engine.find_word_by_id(state.project, matching_events[0].anchor_word_id)
                word_text = w_ev.text if w_ev else ""
            else:
                word_text = ""
    elif target_word_id:
        matching_events = [e for e in target_scene.scene_events if e.anchor_word_id == target_word_id]

    if not matching_events:
        spoken = (
            f"Nenhum efeito sonoro ancorado na palavra '{word_text}'."
            if word_text
            else "Nenhum efeito sonoro ancorado nesta palavra."
        )
        state.telemetry.record_event(
            {
                "category": "SFX_REMOVE_NONE",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": spoken,
                "details": {
                    "word_id": target_word_id,
                    "event_id": target_event_id,
                    "scene_id": target_scene.id,
                },
            }
        )
        return {
            "ok": False,
            "removed_count": 0,
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

    removed_names = [e.name for e in matching_events]
    removed_ids = {e.id for e in matching_events}
    names_str = ", ".join(removed_names)
    state.push_undo(f"Remoção de efeito sonoro '{names_str}'")

    target_scene.scene_events = [e for e in target_scene.scene_events if e.id not in removed_ids]

    # Se algum evento removido havia aberto espaço com Ripple (pushed_ripple_ms > 0), recua as falas sem invadir prev_ln
    total_reclaimed_ms = 0
    for rm_ev in matching_events:
        pushed = int(getattr(rm_ev, "pushed_ripple_ms", 0) or 0)
        if pushed > 0:
            ev_ln = None
            if rm_ev.anchor_word_id:
                _, ev_ln, _ = state.audio_engine.find_word_by_id(state.project, rm_ev.anchor_word_id)
            elif target_scene.lines:
                ev_ln = target_scene.lines[0]
            if ev_ln is None:
                ev_ln = ln_found
            if ev_ln is not None:
                reclaim = _compute_safe_ripple_reclaim_ms(state.project, ev_ln.id, pushed)
                if reclaim > 0:
                    state.audio_engine._shift_line_and_following_by_ms(state.project, ev_ln.id, -reclaim)
                    total_reclaimed_ms += reclaim
    if total_reclaimed_ms > 0 and word_obj is not None:
        state.project.cursor_ms = word_obj.start_ms

    state.audio_engine.invalidate_mix_cache()

    if len(matching_events) == 1:
        if word_text:
            spoken = f"Efeito sonoro '{removed_names[0]}' removido da palavra '{word_text}'."
        else:
            spoken = f"Efeito sonoro '{removed_names[0]}' removido da cena."
    else:
        if word_text:
            spoken = f"{len(matching_events)} efeitos sonoros ({names_str}) removidos da palavra '{word_text}'."
        else:
            spoken = f"{len(matching_events)} efeitos sonoros ({names_str}) removidos da cena."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "action": "SFX_REMOVED",
                "scene_id": target_scene.id,
                "word_id": target_word_id,
                "removed_event_ids": list(removed_ids),
                "removed_names": removed_names,
                "removed_count": len(matching_events),
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "removed_count": len(matching_events),
        "removed_event_ids": list(removed_ids),
        "removed_names": removed_names,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/sfx/update-event")
def update_anchored_sfx_event(req: SfxEventUpdateRequest) -> Dict[str, Any]:
    before_dump = next(
        (ev.model_dump() for act in state.project.acts for sc in act.scenes for ev in sc.scene_events if ev.id == req.event_id),
        None,
    )
    saved_redo = state.push_undo("Edição de efeito sonoro ancorado na cena")
    res = state.audio_engine.update_anchored_event(
        state.project,
        event_id=req.event_id,
        gain_db=req.gain_db,
        delta_gain_db=req.delta_gain_db,
        pan=req.pan,
        delta_pan=req.delta_pan,
        pan_end=req.pan_end,
        delta_pan_end=req.delta_pan_end,
        offset_ms=req.offset_ms,
        delta_offset_ms=req.delta_offset_ms,
        entry_mode=req.entry_mode,
        layer=req.layer,
        spatial_preset=req.spatial_preset,
        loop_scene=req.loop_scene,
        fade_in_ms=req.fade_in_ms,
        fade_out_ms=req.fade_out_ms,
        muted=req.muted,
        end_anchor_word_id=req.end_anchor_word_id,
        clear_end_anchor=req.clear_end_anchor,
        auto_preview=req.auto_preview,
    )
    no_op_limit = bool(res.get("hit_limit") and before_dump is not None and res.get("event") == before_dump)
    if not res.get("ok") or no_op_limit:
        state.rollback_last_undo(saved_redo)
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event(
        {
            "category": "SFX_EVENT_UPDATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Efeito sonoro ancorado atualizado"),
            "details": {
                "event_id": req.event_id,
                "event": res.get("event"),
                "hit_limit": res.get("hit_limit"),
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@app.post("/api/sfx/copy")
def copy_anchored_sfx_event(req: SfxCopyRequest = SfxCopyRequest()) -> Dict[str, Any]:
    target_ev: Optional[AnchoredEvent] = None
    if req.event_id:
        for act in state.project.acts:
            for sc in act.scenes:
                target_ev = next((e for e in sc.scene_events if e.id == req.event_id), None)
                if target_ev:
                    break
            if target_ev:
                break
    else:
        wid = req.word_id or state.project.selected_word_id
        for act in state.project.acts:
            for sc in act.scenes:
                if req.scene_id and sc.id != req.scene_id:
                    continue
                if wid:
                    target_ev = next((e for e in reversed(sc.scene_events) if e.anchor_word_id == wid), None)
                if target_ev:
                    break
            if target_ev:
                break

    if not target_ev:
        _, _, w_obj = state.audio_engine.find_word_by_id(state.project, req.word_id or state.project.selected_word_id)
        w_hint = f" na palavra '{w_obj.text}'" if w_obj else ""
        spoken = f"Nenhum efeito sonoro ancorado{w_hint} para copiar. Use Ctrl+Shift+C para copiar o texto da fala."
        state.telemetry.record_event({"category": "ANOMALY", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": spoken})
        return {"ok": False, "spoken": spoken}

    payload = serialize_sfx_clipboard(target_ev)
    plugs = len(target_ev.fx_chain or [])
    spoken = f"Efeito '{target_ev.name}' copiado com volume, posição e {plugs} plugin(s)."
    state.telemetry.record_event({"category": "SFX_COPIED", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": spoken, "details": {"event_id": target_ev.id, "plugins": plugs}})
    return {"ok": True, "event_id": target_ev.id, "clipboard_payload": payload, "spoken": spoken}


@app.post("/api/sfx/paste")
def paste_sfx_at_cursor(req: SfxPasteRequest = SfxPasteRequest()) -> Dict[str, Any]:
    files = list(req.file_paths or [])
    if req.file_path and req.file_path.strip():
        files.insert(0, req.file_path.strip())
    saved_redo = state.push_undo("Colagem de efeito sonoro ou áudio na cena")
    res = paste_from_clipboard_payload(
        state.project,
        state.audio_engine,
        state.sfx_librarian,
        state.base_dir,
        word_id=req.word_id,
        scene_id=req.scene_id,
        file_paths=files,
        raw_text=req.clipboard_text,
        auto_preview=req.auto_preview,
    )
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event({"category": "ANOMALY", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Falha ao colar SFX")})
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event({"category": "SFX_PASTED", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Efeito colado"), "details": {"kind": res.get("kind"), "event_id": (res.get("event") or {}).get("id")}})
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@app.post("/api/sfx/generate")
def generate_sfx_endpoint(req: SfxGenerateRequest) -> Dict[str, Any]:
    res = state.elevenlabs.generate_sound_effect(
        prompt=req.prompt,
        duration_seconds=req.duration_seconds,
        prompt_influence=req.prompt_influence,
        loop=req.loop,
        output_library_folder=None,
        sfx_librarian=state.sfx_librarian,
    )
    if not res.get("ok"):
        return {**res, "project": state.project.model_dump()}

    asset_meta = res.get("asset_meta")
    anchored_evt = None
    if req.anchor_at_cursor and asset_meta:
        state.push_undo(f"Ancoragem de efeito gerado '{req.prompt}'")
        anchored_evt = state.audio_engine.anchor_sfx_to_word(
            state.project,
            asset_meta,
            word_id=state.project.selected_word_id,
            layer=req.layer or StemLayer.SFX,
            loop_scene=req.loop,
        )
        state.auto_save()

    state.telemetry.record_event(
        {
            "category": "SFX_GENERATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", f"Efeito gerado: {req.prompt}"),
            "details": {
                "prompt": req.prompt,
                "file_path": res.get("file_path"),
                "cache_hash": res.get("cache_hash"),
                "anchored_event_id": anchored_evt.id if anchored_evt else None,
            },
        }
    )
    return {
        **res,
        "asset": asset_meta,
        "sfx_id": asset_meta.get("id") if isinstance(asset_meta, dict) else None,
        "anchored_event": anchored_evt.model_dump() if anchored_evt else None,
        "project": state.project.model_dump(),
    }


@app.post("/api/export")
@app.post("/api/project/export")
def export_project_endpoint(req: ExportProjectRequest) -> Dict[str, Any]:
    res = state.export_service.export_project(
        state.project,
        audio_engine=state.audio_engine,
        scope=req.scope,
        delivery=req.delivery,
        audio_format=req.format,
        sample_rate=req.sample_rate,
        lufs_preset=req.lufs_preset,
        export_subtitles=req.export_subtitles,
        subtitles_srt=req.subtitles_srt,
        subtitles_vtt=req.subtitles_vtt,
        subtitles_txt=req.subtitles_txt,
        embed_chapters=req.embed_chapters,
        output_dir=req.output_dir,
        scene_id=req.scene_id or state.project.selected_scene_id,
    )
    files_list = res.get("files", [])
    spoken = res.get("spoken") or f"Exportação concluída com {len(files_list)} arquivo(s)."
    state.telemetry.record_event(
        {
            "category": "EXPORT_PROJECT",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scope": req.scope,
                "delivery": req.delivery,
                "format": req.format,
                "lufs_preset": req.lufs_preset,
                "files_count": len(files_list),
                "export_dir": res.get("export_dir"),
            },
        }
    )
    return {**res, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/script/adjust-timing")
def adjust_script_timing(req: ScriptAdjustTimingRequest) -> Dict[str, Any]:
    before_starts = [ln.start_ms for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    saved_redo = state.push_undo("Ajuste de pausa dramática / timing entre falas")
    res = state.audio_engine.adjust_line_dramatic_pause(
        state.project,
        line_id=req.line_id,
        delta_ms=req.delta_ms,
        abs_gap_ms=req.abs_gap_ms,
        line_ids=req.line_ids,
        auto_preview=req.auto_preview,
    )
    after_starts = [ln.start_ms for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    no_op_limit = bool(res.get("hit_limit") and before_starts == after_starts)
    if not res.get("ok") or no_op_limit:
        state.rollback_last_undo(saved_redo)
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event(
        {
            "category": "TIMING_ADJUSTED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Timing entre falas ajustado"),
            "details": {
                "line_id": res.get("line_id"),
                "line_ids": res.get("line_ids"),
                "gap_ms": res.get("gap_ms"),
                "shift_ms": res.get("shift_ms"),
                "hit_limit": res.get("hit_limit"),
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/cut-word")
def cut_word(
    word_id: Optional[str] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
) -> Dict[str, Any]:
    saved_redo = state.push_undo("Corte de palavra ou seleção de intervalo")
    explicit_range = start_ms is not None and end_ms is not None and int(end_ms) > int(start_ms)
    if explicit_range:
        # Intervalo explícito (seleção Shift+Setas no frontend): um único corte de intervalo
        state.project.selection_start_ms = int(start_ms)
        state.project.selection_end_ms = int(end_ms)
        res = state.audio_engine.delete_word_or_selection_with_ripple(state.project, None)
        res["explicit_range"] = {"start_ms": int(start_ms), "end_ms": int(end_ms)}
    else:
        res = state.audio_engine.delete_word_or_selection_with_ripple(state.project, word_id)
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res["spoken"],
            "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/preview-cut")
def preview_cut(word_id: Optional[str] = None) -> Dict[str, Any]:
    return state.audio_engine.preview_cut_boundary_microloop(state.project, word_id)


@app.post("/api/script/record/start")
def start_mic_recording(
    req: Optional[ScriptRecordStartRequest] = None,
    line_id: Optional[str] = None,
    scene_id: Optional[str] = None,
    is_overdub: Optional[bool] = None,
    monitor_existing: Optional[bool] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    target_line_id = (req.line_id if req else None) or line_id
    target_scene_id = (req.scene_id if req else None) or scene_id
    opt_overdub = (req.is_overdub if req else False) or (is_overdub is True)
    opt_monitor = (
        req.monitor_existing
        if req and req.monitor_existing is not None
        else (monitor_existing if monitor_existing is not None else True)
    )
    opt_as_layer = (req.as_layer if req else False) or (as_layer is True)
    opt_label = (req.label if req else None) or label

    res = state.audio_engine.start_recording(
        state.project,
        line_id=target_line_id,
        scene_id=target_scene_id,
        is_overdub=opt_overdub,
        monitor_existing=opt_monitor,
        as_layer=opt_as_layer,
        label=opt_label,
    )
    event_category = "OVERDUB_RECORD_START" if opt_overdub else "RECORD_START"
    state.telemetry.record_event(
        {
            "category": event_category,
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Gravação iniciada"),
            "details": {
                **res,
                "is_overdub": opt_overdub,
                "monitor_existing": opt_monitor,
                "as_layer": opt_as_layer,
            },
        }
    )
    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/record/stop")
def stop_mic_recording(
    req: Optional[ScriptRecordStopRequest] = None,
    line_id: Optional[str] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    target_line_id = (req.line_id if req else None) or line_id
    req_as_layer = req.as_layer if req and req.as_layer is not None else as_layer
    req_label = req.label if req else label

    is_overdub = getattr(state.audio_engine, "is_overdub", False)
    undo_label = (
        "Gravação de overdub (camada de voz)"
        if (is_overdub or req_as_layer)
        else "Gravação de voz por microfone"
    )
    saved_redo = state.push_undo(undo_label)

    res = state.audio_engine.stop_recording(
        state.project,
        state.whisper,
        as_layer=req_as_layer,
        label=req_label,
    )
    event_category = "OVERDUB_RECORD_STOP" if is_overdub else "RECORD_STOP"
    state.telemetry.record_event(
        {
            "category": event_category,
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Gravação finalizada"),
            "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)

    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/import")
@app.post("/api/script/import-audio")
def import_audio_to_script(
    req: Optional[ScriptImportRequest] = None,
    line_id: Optional[str] = None,
    source_path: Optional[str] = None,
    file_path: Optional[str] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    target_file = (
        (req.target_file_path if req else "")
        or source_path
        or file_path
        or ""
    ).strip()

    if not target_file:
        return {
            "ok": False,
            "spoken": "Caminho do arquivo de áudio não fornecido.",
            "project": state.project.model_dump(),
        }

    target_line_id = (req.line_id if req else None) or line_id or state.project.selected_line_id
    opt_as_layer = (req.as_layer if req else False) or (as_layer is True)
    opt_label = (req.label if req else None) or label
    opt_scene_id = req.scene_id if req else None
    opt_speaker = req.speaker if req else None

    _, line = state.audio_engine.find_line_by_id(state.project, target_line_id)
    speaker_name = line.speaker if line else (opt_speaker or "Locutor")

    action_label = (
        f"Importação de nova camada de áudio para {speaker_name}"
        if opt_as_layer
        else f"Importação de áudio para fala de {speaker_name}"
    )
    saved_redo = state.push_undo(action_label)

    res = state.audio_engine.import_audio_file(
        state.project,
        state.whisper,
        source_path=target_file,
        line_id=target_line_id,
        scene_id=opt_scene_id,
        speaker=opt_speaker,
        as_layer=opt_as_layer,
        label=opt_label,
    )

    if res.get("ok"):
        state.telemetry.record_event(
            {
                "category": "AUDIO_IMPORTED_TO_TRACK",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": state.project.cursor_ms,
                "summary": res.get("spoken", "Importação de áudio processada"),
                "details": {
                    **res,
                    "as_layer": opt_as_layer,
                    "label": opt_label,
                },
            }
        )
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)

    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/selection")
def set_script_selection(
    req: Optional[ScriptSelectionRequest] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    clear: Optional[bool] = None,
) -> Dict[str, Any]:
    is_clear = (req.clear if req else False) or (clear is True)
    if is_clear:
        state.project.selection_start_ms = None
        state.project.selection_end_ms = None
        spoken = "Seleção de intervalo limpa."
    else:
        s_ms = req.start_ms if req and req.start_ms is not None else start_ms
        e_ms = req.end_ms if req and req.end_ms is not None else end_ms
        if s_ms is not None:
            state.project.selection_start_ms = max(0, s_ms)
        if e_ms is not None:
            state.project.selection_end_ms = max(0, e_ms)
        if (
            state.project.selection_start_ms is not None
            and state.project.selection_end_ms is not None
            and state.project.selection_start_ms > state.project.selection_end_ms
        ):
            state.project.selection_start_ms, state.project.selection_end_ms = (
                state.project.selection_end_ms,
                state.project.selection_start_ms,
            )

        if state.project.selection_start_ms is not None and state.project.selection_end_ms is not None:
            dur = state.project.selection_end_ms - state.project.selection_start_ms
            spoken = (
                f"Seleção de intervalo marcada de {(state.project.selection_start_ms / 1000.0):.2f}s "
                f"a {(state.project.selection_end_ms / 1000.0):.2f}s (duração: {dur} ms)."
            )
        elif state.project.selection_start_ms is not None:
            spoken = f"Início de seleção marcado em {(state.project.selection_start_ms / 1000.0):.2f}s."
        elif state.project.selection_end_ms is not None:
            spoken = f"Fim de seleção marcado em {(state.project.selection_end_ms / 1000.0):.2f}s."
        else:
            spoken = "Nenhum ponto de seleção especificado."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "selection_start_ms": state.project.selection_start_ms,
                "selection_end_ms": state.project.selection_end_ms,
            },
        }
    )
    return {
        "ok": True,
        "selection_start_ms": state.project.selection_start_ms,
        "selection_end_ms": state.project.selection_end_ms,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }


@app.post("/api/script/batch-cleanup")
def api_batch_cleanup(req: BatchCleanupRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo("Limpeza em lote da voz")
    res = state.audio_engine.batch_cleanup(
        state.project,
        action=req.action,
        attenuation_db=req.attenuation_db if req.attenuation_db is not None else -12.0,
        max_pause_ms=req.max_pause_ms if req.max_pause_ms is not None else 400.0,
        line_id=req.line_id,
    )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Limpeza em lote processada"),
            "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/analyze-markers")
def analyze_script_markers(req: AnalyzeMarkersRequest = AnalyzeMarkersRequest()) -> Dict[str, Any]:
    target_id = req.line_id or state.project.selected_line_id
    _, line = state.audio_engine.find_line_by_id(state.project, target_id)
    if not line or not line.audio_path:
        return {"ok": False, "spoken": "Fala ou áudio não encontrado para análise de Raio-X."}
    raw_sig = state.audio_engine._load_wav_cached(line.audio_path)
    if raw_sig is None:
        return {"ok": False, "spoken": "Falha ao carregar áudio da fala."}
    state.push_undo("Raio-X Semântico da fala")
    markers = state.audio_engine.dsp.analyze_semantic_xray(raw_sig, line.id, line.start_ms)
    line.acoustic_markers = markers
    state.audio_engine.invalidate_mix_cache()
    state.auto_save()
    return {
        "ok": True,
        "line_id": line.id,
        "markers": [m.model_dump() for m in markers],
        "count": len(markers),
        "spoken": f"Raio-X Semântico: {len(markers)} marcadores acústicos detectados na fala.",
        "project": state.project.model_dump(),
    }


@app.post("/api/script/paste")
def paste_script(req: ScriptPasteRequest) -> Dict[str, Any]:
    all_scenes = [sc for act in state.project.acts for sc in act.scenes]
    target_idx = next((i for i, sc in enumerate(all_scenes) if sc.id == req.scene_id), 0)
    target_scene = all_scenes[target_idx]
    if target_scene.lines:
        last_end = max(ln.end_ms for ln in target_scene.lines)
    else:
        last_end = max((ln.end_ms for sc in all_scenes[:target_idx] for ln in sc.lines), default=0)
    start_offset = (last_end + 300) if last_end > 0 else 0
    known_before = collect_known_speakers(state.project)
    detected: List[str] = []
    new_lines = state.whisper.parse_raw_script_into_lines(
        req.script_text,
        start_offset_ms=start_offset,
        known_speakers=known_before,
        detected_speakers_out=detected,
    )
    state.push_undo("Inserção de novas falas no roteiro")
    _apply_cast_acoustic_inheritance(new_lines)
    new_speakers = _compute_new_speakers(detected, known_before)
    if new_lines:
        following_lines = [ln for sc in all_scenes[target_idx + 1 :] for ln in sc.lines]
        if following_lines:
            base_shift = (
                (new_lines[-1].end_ms - last_end)
                if last_end > 0
                else (max(0, new_lines[-1].end_ms - new_lines[0].start_ms) + 300)
            )
            min_needed_shift = (new_lines[-1].end_ms + 300) - following_lines[0].start_ms
            ripple_ms = max(0, base_shift, min_needed_shift)
            if ripple_ms > 0:
                for sub_ln in following_lines:
                    _shift_line_timing(sub_ln, ripple_ms)
    target_scene.lines.extend(new_lines)
    state.audio_engine.invalidate_mix_cache()
    notes_count = sum(len(ln.editor_notes) for ln in new_lines)
    spoken = f"{len(new_lines)} novas falas adicionadas ao Roteiro Vivo com palavras alinhadas."
    if notes_count:
        spoken += f" {notes_count} comentários do editor (//) preservados e ignorados na síntese."
    if new_speakers:
        spoken += f" Novo personagem: {', '.join(new_speakers)}."
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scene_id": req.scene_id,
                "added_lines": len(new_lines),
                "editor_notes": notes_count,
                "new_speakers": new_speakers,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "added_lines": len(new_lines),
        "new_speakers": new_speakers,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }


def _apply_cast_acoustic_inheritance(new_lines: List[DialogueLine]) -> None:
    """Herança acústica do elenco (voice_cast) para falas recém-criadas (colar/inserir)."""
    for ln in new_lines:
        spk = ln.last_generated_speaker or (ln.speakers[0] if ln.speakers else ln.speaker)
        spk_norm = spk.strip().upper() if spk else ""
        cast = state.project.voice_cast.get(spk_norm)
        if not cast and spk_norm:
            found_k = next((k for k in state.project.voice_cast if k.upper() == spk_norm), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            if not ln.spatial_explicitly_set:
                ln.spatial_preset = cast.spatial_preset
                ln.pan = cast.pan
                ln.gain_db = cast.gain_db
            if not ln.fx_explicitly_set:
                ln.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]
            for trk in ln.voice_tracks:
                if not trk.spatial_explicitly_set:
                    trk.spatial_preset = cast.spatial_preset.value if hasattr(cast.spatial_preset, "value") else str(cast.spatial_preset)
                    trk.pan = cast.pan
                    trk.gain_db = cast.gain_db
                if not trk.fx_explicitly_set:
                    trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]


def _compute_new_speakers(detected: List[str], known_before: Any) -> List[str]:
    known_norm = {normalize_speaker_key(k) for k in known_before}
    out: List[str] = []
    for spk in detected:
        up = spk.strip().upper()
        if up and normalize_speaker_key(up) not in known_norm and up not in out:
            out.append(up)
    return out


@app.post("/api/script/insert-lines")
def insert_script_lines(req: ScriptInsertLinesRequest) -> Dict[str, Any]:
    position = "before" if str(req.position or "after").strip().lower() == "before" else "after"
    anchor_scene, anchor = state.elevenlabs._find_line_and_scene(state.project, req.anchor_line_id)
    if anchor is None or anchor_scene is None:
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Inserção de falas com âncora inexistente: {req.anchor_line_id}",
                "details": {"anchor_line_id": req.anchor_line_id, "position": position},
            }
        )
        return {"ok": False, "spoken": "Fala de referência não encontrada.", "project": state.project.model_dump()}

    flat = [(sc, ln) for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    anchor_flat_idx = next(k for k, (_, ln) in enumerate(flat) if ln.id == anchor.id)
    known_before = collect_known_speakers(state.project)
    default_spk = (req.default_speaker or "").strip() or (
        anchor.speakers[0] if anchor.speakers else anchor.speaker
    )
    if position == "after":
        start_ms = anchor.end_ms + 300
    else:
        prev_ln = flat[anchor_flat_idx - 1][1] if anchor_flat_idx > 0 else None
        has_neg_overlap = prev_ln is not None and (
            anchor.start_ms < prev_ln.end_ms
            or (anchor.custom_gap_ms is not None and anchor.custom_gap_ms < 0)
        )
        start_ms = max(anchor.start_ms, prev_ln.end_ms + 300) if has_neg_overlap else anchor.start_ms
    detected: List[str] = []
    new_lines = state.whisper.parse_raw_script_into_lines(
        req.script_text or "",
        start_offset_ms=start_ms,
        known_speakers=known_before,
        default_speaker=default_spk,
        detected_speakers_out=detected,
    )
    if not new_lines:
        return {"ok": False, "spoken": "Nenhuma fala para inserir.", "project": state.project.model_dump()}

    state.push_undo("Inserção de falas entre falas")
    _apply_cast_acoustic_inheritance(new_lines)
    new_speakers = _compute_new_speakers(detected, known_before)

    # Ripple: tudo o que vem depois do ponto de inserção (inclui a âncora quando "antes")
    inserted_span = max(0, new_lines[-1].end_ms - new_lines[0].start_ms)
    shift_ms = inserted_span + 300
    first_shift_idx = anchor_flat_idx + 1 if position == "after" else anchor_flat_idx
    if first_shift_idx < len(flat):
        first_shifted = flat[first_shift_idx][1]
        min_shift_for_next = (new_lines[-1].end_ms + 300) - first_shifted.start_ms
        if min_shift_for_next > shift_ms:
            shift_ms = min_shift_for_next
        if first_shifted.custom_gap_ms is not None and first_shifted.custom_gap_ms < 0:
            first_shifted.custom_gap_ms = None
            first_shifted.timing_explicitly_set = False
    for _, ln in flat[first_shift_idx:]:
        _shift_line_timing(ln, shift_ms)

    anchor_idx_in_scene = next(k for k, ln in enumerate(anchor_scene.lines) if ln.id == anchor.id)
    insert_at = anchor_idx_in_scene + 1 if position == "after" else anchor_idx_in_scene
    anchor_scene.lines[insert_at:insert_at] = new_lines

    first = new_lines[0]
    state.project.selected_scene_id = anchor_scene.id
    state.project.selected_line_id = first.id
    state.project.selected_word_id = first.words[0].id if first.words else None
    state.project.cursor_ms = first.start_ms
    state.audio_engine.invalidate_mix_cache()

    inserted_ids = [ln.id for ln in new_lines]
    where = "depois" if position == "after" else "antes"
    spoken = f"{len(new_lines)} fala(s) inserida(s) {where} da fala de {anchor.speaker}."
    if new_speakers:
        spoken += f" Novo personagem: {', '.join(new_speakers)}."
    state.telemetry.record_event(
        {
            "category": "SCRIPT_LINES_INSERTED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "anchor_line_id": anchor.id,
                "position": position,
                "inserted_line_ids": inserted_ids,
                "new_speakers": new_speakers,
                "ripple_shift_ms": shift_ms,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "inserted_line_ids": inserted_ids,
        "new_speakers": new_speakers,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }


def _strip_audio_tags_str(text: str) -> str:
    import re as _re
    return _re.sub(r"\s+", " ", _re.sub(r"\[[^\]]*\]", " ", text or "")).strip()


def delete_lines_from_project(
    project: ProjectModel,
    target_line_ids: List[str],
    audio_engine: Optional[AudioEngine] = None,
) -> Dict[str, Any]:
    """Apaga 1 ou mais falas do projeto aplicando Ripple no tempo e removendo SFX órfãos."""
    flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
    req_set = {lid for lid in target_line_ids if lid}
    matching = [(sc, ln) for sc, ln in flat if ln.id in req_set]
    if not matching:
        return {"ok": False, "spoken": "Fala não encontrada para apagar."}

    deleted_ids = [ln.id for _, ln in matching]
    deleted_speakers = [ln.speaker for _, ln in matching]
    first_deleted_sc, first_deleted_ln = matching[0]
    first_deleted_idx_in_scene = next(
        (i for i, ln in enumerate(first_deleted_sc.lines) if ln.id == first_deleted_ln.id), 0
    )
    first_deleted_global_idx = next(
        (i for i, (_, ln) in enumerate(flat) if ln.id == first_deleted_ln.id), 0
    )

    total_ripple_ms = 0
    # Aplica Ripple para cada fala removida em ordem
    for del_id in deleted_ids:
        cur_flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
        idx = next((k for k, (_, ln) in enumerate(cur_flat) if ln.id == del_id), -1)
        if idx < 0:
            continue
        del_sc, del_ln = cur_flat[idx]
        prev_ln = cur_flat[idx - 1][1] if idx > 0 else None
        del_word_ids = {w.id for w in del_ln.words}
        for trk in del_ln.voice_tracks:
            del_word_ids.update(w.id for w in trk.words)

        # Realoca AMBIENCE/MUSIC para a próxima fala (ou anterior se última) na mesma cena; remove apenas SFX pontuais
        reclaim_pushed_ms = _relocate_or_prune_events_for_deleted_line(del_sc, del_id, del_word_ids)

        if reclaim_pushed_ms > 0:
            actual_reclaim = _compute_safe_ripple_reclaim_ms(project, del_ln.id, reclaim_pushed_ms)
            if actual_reclaim > 0:
                for _, sub_ln in cur_flat[idx:]:
                    _shift_line_timing(sub_ln, -actual_reclaim)
                total_ripple_ms += actual_reclaim

        if idx + 1 < len(cur_flat):
            nxt_ln = cur_flat[idx + 1][1]
            delta = nxt_ln.start_ms - del_ln.start_ms
            if delta <= 0:
                delta = max(0, del_ln.end_ms - del_ln.start_ms) + 300
            min_nxt_start = max(0, int(prev_ln.end_ms)) if prev_ln is not None else 0
            if nxt_ln.start_ms >= min_nxt_start and nxt_ln.start_ms - delta < min_nxt_start:
                delta = max(0, nxt_ln.start_ms - min_nxt_start)
            if delta > 0:
                for _, sub_ln in cur_flat[idx + 1 :]:
                    _shift_line_timing(sub_ln, -delta)
                total_ripple_ms += delta

        _clear_dangling_event_refs(project, del_word_ids, {del_id})
        del_sc.lines = [ln for ln in del_sc.lines if ln.id != del_id]

    # Se todas as falas do projeto foram apagadas, mantém 1 fala vazia na cena para não quebrar a navegação
    remaining_flat = [(sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines]
    if not remaining_flat:
        placeholder = DialogueLine(
            id="line-1",
            speaker=first_deleted_ln.speaker or "NARRADOR",
            text="",
            start_ms=0,
            end_ms=1000,
            words=[],
        )
        first_deleted_sc.lines.append(placeholder)
        remaining_flat = [(first_deleted_sc, placeholder)]

    if first_deleted_sc.lines:
        next_idx_in_sc = min(first_deleted_idx_in_scene, len(first_deleted_sc.lines) - 1)
        next_sc = first_deleted_sc
        next_ln = first_deleted_sc.lines[next_idx_in_sc]
    else:
        next_global_idx = min(first_deleted_global_idx, len(remaining_flat) - 1)
        next_sc, next_ln = remaining_flat[next_global_idx]
        next_idx_in_sc = next(
            (i for i, ln in enumerate(next_sc.lines) if ln.id == next_ln.id), 0
        )

    project.selected_scene_id = next_sc.id
    project.selected_line_id = next_ln.id
    project.selected_word_id = next_ln.words[0].id if next_ln.words else None
    project.cursor_ms = next_ln.words[0].start_ms if next_ln.words else next_ln.start_ms
    project.selection_start_ms = None
    project.selection_end_ms = None

    if audio_engine is not None:
        audio_engine.invalidate_mix_cache()

    next_text = _strip_audio_tags_str(next_ln.text) or "fala vazia"
    next_summary = f"{next_ln.speaker}: {next_text} ({next_idx_in_sc + 1} de {len(next_sc.lines)})."
    if len(deleted_ids) == 1:
        spoken = f"Fala de {deleted_speakers[0]} apagada. {next_summary}"
    else:
        spoken = f"{len(deleted_ids)} falas apagadas. {next_summary}"

    return {
        "ok": True,
        "deleted_line_ids": deleted_ids,
        "deleted_count": len(deleted_ids),
        "next_line_id": next_ln.id,
        "next_scene_id": next_sc.id,
        "ripple_shift_ms": total_ripple_ms,
        "spoken": spoken,
    }


@app.post("/api/script/delete-lines")
def api_delete_script_lines(req: ScriptDeleteLinesRequest = ScriptDeleteLinesRequest()) -> Dict[str, Any]:
    raw_ids: List[str] = []
    if req.line_ids:
        raw_ids.extend([lid for lid in req.line_ids if lid])
    if req.line_id and req.line_id not in raw_ids:
        raw_ids.append(req.line_id)
    if not raw_ids and state.project.selected_line_id:
        raw_ids.append(state.project.selected_line_id)

    flat_ids = {ln.id for act in state.project.acts for sc in act.scenes for ln in sc.lines}
    valid_ids = [lid for lid in raw_ids if lid in flat_ids]
    if not valid_ids:
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Exclusão de fala(s) inexistente(s): {raw_ids}",
                "details": {"requested_line_ids": raw_ids},
            }
        )
        return {
            "ok": False,
            "spoken": "Fala não encontrada para apagar.",
            "project": state.project.model_dump(),
        }

    label = "Exclusão de fala" if len(valid_ids) == 1 else f"Exclusão de {len(valid_ids)} falas"
    state.push_undo(label)
    res = delete_lines_from_project(state.project, valid_ids, state.audio_engine)
    state.telemetry.record_event(
        {
            "category": "SCRIPT_LINES_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res["spoken"],
            "details": {
                "deleted_line_ids": res.get("deleted_line_ids", []),
                "deleted_count": res.get("deleted_count", 0),
                "next_line_id": res.get("next_line_id"),
                "ripple_shift_ms": res.get("ripple_shift_ms", 0),
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@app.post("/api/script/update-line")
def update_script_line(req: LineTextUpdateRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo("Edição de texto ou personagem da fala")
    res = state.elevenlabs.update_line_text(
        state.project,
        line_id=req.line_id,
        new_text=req.text,
        speaker=req.speaker,
        active_panel=req.active_panel,
    )
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        return res
    state.auto_save()
    if req.synthesize_now:
        synth_res = state.elevenlabs.generate_dialogue_line(
            state.project,
            line_id=req.line_id,
            force_new_take=False,
            auto_play=True,
            active_panel=req.active_panel,
        )
        state.auto_save()
        return {
            **synth_res,
            "new_speakers": res.get("new_speakers", []),
            "project": state.project.model_dump(),
        }
    return {**res, "project": state.project.model_dump()}


# --- Rotas de Integração e Economia Financeira ElevenLabs ---
@app.get("/api/elevenlabs/status")
def get_elevenlabs_status(
    line_id: Optional[str] = None,
    active_panel: str = "SCRIPT",
    fetch_live: bool = True,
) -> Dict[str, Any]:
    res = state.elevenlabs.get_subscription_and_cost_status(
        state.project, line_id=line_id, active_panel=active_panel, fetch_live=fetch_live
    )
    return {**res, "project": state.project.model_dump()}


@app.post("/api/elevenlabs/config")
def update_elevenlabs_config(req: ElevenLabsConfigRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo("Alteração do motor ElevenLabs")
    res: Dict[str, Any] = {"ok": True}
    if req.api_key is not None:
        res = state.elevenlabs.set_api_key(req.api_key, state.project, active_panel=req.active_panel)
    if req.quality_mode is not None or req.direction is not None:
        res = state.elevenlabs.toggle_quality_mode(
            state.project, target_mode=req.quality_mode, direction=req.direction, active_panel=req.active_panel
        )
    elif req.api_key is None:
        res = state.elevenlabs.toggle_quality_mode(state.project, active_panel=req.active_panel)
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/elevenlabs/cast")
def update_elevenlabs_cast(req: ElevenLabsCastUpdateRequest) -> Dict[str, Any]:
    speaker_name = req.speaker or req.character_name or "NARRADOR"
    saved_redo = state.push_undo(f"Escalação de voz de {speaker_name}")
    res = state.elevenlabs.cycle_speaker_voice(
        state.project,
        speaker=speaker_name,
        target_voice_id=req.voice_id,
        direction=req.direction,
        active_panel=req.active_panel,
    )
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.get("/api/elevenlabs/voices")
def search_elevenlabs_voices(
    q: str = "",
    gender: str = "",
    category: str = "",
    age: str = "",
    language: str = "",
    sort_by: str = "recent",
    refresh: bool = False,
    active_panel: str = "VOICE_EXPLORER",
) -> Dict[str, Any]:
    return state.elevenlabs.search_voice_catalog(
        state.project,
        query=q,
        gender=gender,
        category=category,
        age=age,
        language=language,
        sort_by=sort_by,
        force_refresh=refresh,
        active_panel=active_panel,
    )


@app.post("/api/elevenlabs/voices/favorite")
def toggle_elevenlabs_voice_favorite(req: ElevenLabsVoiceFavoriteToggleRequest) -> Dict[str, Any]:
    return state.elevenlabs.toggle_voice_favorite(
        project=state.project,
        voice_id=req.voice_id,
        voice_name=req.voice_name or "",
        public_owner_id=req.public_owner_id or "",
        tab=req.tab,
        active_panel=req.active_panel,
    )


@app.post("/api/elevenlabs/voices/delete")
def delete_elevenlabs_voice(req: ElevenLabsVoiceDeleteRequest) -> Dict[str, Any]:
    return state.elevenlabs.delete_voice_from_account(
        project=state.project,
        voice_id=req.voice_id,
        voice_name=req.voice_name or "",
        active_panel=req.active_panel,
    )


@app.post("/api/elevenlabs/voices/preview")
def preview_elevenlabs_voice(req: ElevenLabsVoicePreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_voice_sample_zero_cost(
        state.project,
        voice_id=req.voice_id,
        active_panel=req.active_panel,
    )


# --- Voice Design (Criação por Prompt) ---

@app.post("/api/elevenlabs/voice-design/generate")
def generate_voice_design_previews(req: ElevenLabsVoiceDesignGenerateRequest) -> Dict[str, Any]:
    return state.elevenlabs.generate_voice_design_previews(
        project=state.project,
        prompt=req.prompt,
        preview_text=req.preview_text,
        gender=req.gender,
        age=req.age,
        accent=req.accent,
        accent_strength=req.accent_strength,
        active_panel=req.active_panel,
    )


@app.post("/api/elevenlabs/voice-design/preview")
def preview_voice_design(req: ElevenLabsVoiceDesignPreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_voice_design_sample(
        project=state.project,
        generated_voice_id=req.generated_voice_id,
        active_panel=req.active_panel,
    )


@app.post("/api/elevenlabs/voice-design/save")
def save_voice_design(req: ElevenLabsVoiceDesignSaveRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo(f"Criação da voz '{req.voice_name}' via Voice Design")
    res = state.elevenlabs.create_designed_voice(
        project=state.project,
        generated_voice_id=req.generated_voice_id,
        voice_name=req.voice_name,
        voice_description=req.voice_description or "",
        target_speaker=req.target_speaker,
        active_panel=req.active_panel,
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    res["project"] = state.project.model_dump()
    return res


@app.post("/api/elevenlabs/voice-profile")
def update_voice_profile(req: ElevenLabsVoiceProfileUpdateRequest) -> Dict[str, Any]:
    speaker_name = (req.speaker or "NARRADOR").strip().upper()
    saved_redo = state.push_undo(f"Atualização do perfil de voz de {speaker_name}")
    effective_profile = req.voice_profile if req.voice_profile is not None else req.profile
    res = state.elevenlabs.update_speaker_voice_profile(
        project=state.project,
        speaker=speaker_name,
        profile=effective_profile,
        active_panel=req.active_panel,
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    res["project"] = state.project.model_dump()
    return res


# --- Shared Voice Library (Biblioteca da Comunidade) ---

@app.get("/api/elevenlabs/community/voices")
def get_community_voices(
    search: str = "",
    page: int = 0,
    page_size: int = 30,
    gender: str = "",
    age: str = "",
    accent: str = "",
    language: str = "",
    category: str = "",
    sort_by: str = "recent",
    active_panel: str = "COMMUNITY_VOICES",
) -> Dict[str, Any]:
    return state.elevenlabs.search_community_voices(
        project=state.project,
        search=search,
        page=page,
        page_size=page_size,
        gender=gender,
        age=age,
        accent=accent,
        language=language,
        category=category,
        sort_by=sort_by,
        active_panel=active_panel,
    )


@app.post("/api/elevenlabs/community/preview")
def preview_community_voice(req: ElevenLabsCommunityPreviewRequest) -> Dict[str, Any]:
    return state.elevenlabs.preview_community_voice(
        project=state.project,
        voice_id=req.voice_id,
        preview_url=req.preview_url,
        voice_name=req.voice_name or "",
        active_panel=req.active_panel,
    )


@app.post("/api/elevenlabs/community/add")
def add_community_voice(req: ElevenLabsCommunityAddRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo(f"Adição da voz '{req.new_name}' da comunidade")
    res = state.elevenlabs.add_community_voice_to_account(
        project=state.project,
        public_owner_id=req.public_owner_id,
        voice_id=req.voice_id,
        new_name=req.new_name,
        target_speaker=req.target_speaker,
        as_layer=bool(req.as_layer),
        active_panel=req.active_panel,
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    res["project"] = state.project.model_dump()
    return res


@app.post("/api/elevenlabs/regenerate-segment")
def regenerate_elevenlabs_segment(req: ElevenLabsRegenerateSegmentRequest) -> Dict[str, Any]:
    saved_redo = state.push_undo("Regeneração de trecho da fala")
    try:
        res = state.elevenlabs.regenerate_line_segment(
            state.project,
            line_id=req.line_id,
            start_word_id=req.start_word_id,
            end_word_id=req.end_word_id,
            force_new_take=req.force_new_take,
            speaker=req.speaker,
            active_panel=req.active_panel,
        )
    except Exception as exc:  # pragma: no cover - rede de segurança
        res = {"ok": False, "spoken": f"Falha ao regenerar o trecho: {type(exc).__name__}."}
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Regeneração de trecho falhou: {res.get('spoken', '')}",
                "details": {
                    "line_id": req.line_id,
                    "start_word_id": req.start_word_id,
                    "end_word_id": req.end_word_id,
                },
            }
        )
        return {**res, "project": state.project.model_dump()}
    state.auto_save()
    state.telemetry.record_event(
        {
            "category": "ELEVENLABS_SEGMENT_REGENERATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", ""),
            "details": {
                "line_id": req.line_id,
                "start_word_id": req.start_word_id,
                "end_word_id": req.end_word_id,
                "segment_text": res.get("segment_text", ""),
                "char_cost": res.get("char_cost", 0),
                "credits_charged": res.get("credits_charged", 0.0),
                "cache_hit": res.get("cache_hit", False),
                "delta_ms": res.get("delta_ms", 0),
                "take_path": res.get("take_path", ""),
                "fallback_full_line": bool(res.get("fallback_full_line", False)),
                "force_new_take": req.force_new_take,
            },
        }
    )
    return {**res, "project": state.project.model_dump()}


@app.post("/api/elevenlabs/append-layer")
def api_append_voice_layer(req: ElevenLabsAppendLayerRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    speaker_name = line.speaker if line else "Personagem"
    saved_redo = state.push_undo(f"Adição de camada de voz '{req.voice_name}' na fala de {speaker_name}")
    res = state.elevenlabs.append_voice_layer(
        state.project,
        line_id=req.line_id,
        voice_id=req.voice_id,
        voice_name=req.voice_name,
        speaker=req.speaker,
        spatial_preset=req.spatial_preset,
        active_panel=req.active_panel or "VOICE_EXPLORER",
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/elevenlabs/generate-line")
def generate_elevenlabs_line(req: ElevenLabsGenerateLineRequest) -> Dict[str, Any]:
    undo_label = "Geração de novo take de voz na fala" if req.force_new_take else "Síntese de voz da fala"
    saved_redo = state.push_undo(undo_label)
    res = state.elevenlabs.generate_dialogue_line(
        state.project,
        line_id=req.line_id,
        force_new_take=req.force_new_take,
        auto_play=req.auto_play,
        active_panel=req.active_panel,
        speaker=req.speaker,
    )
    if res.get("ok", True):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


# --- Rotas de Gerenciamento de Pistas de Voz (Falas 1:N) ---
@app.post("/api/lines/tracks/toggle")
@app.post("/api/script/lines/{line_id}/tracks/{track_id}/toggle")
def toggle_voice_track(
    req: Optional[LineTrackToggleRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    enabled_val = req.enabled if req else None
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Alternância da faixa '{target_track.label}' na fala de {line.speaker}")
    line.toggle_track_enabled(target_track.id, enabled=enabled_val)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa {target_track.label} {'ativada' if target_track.enabled else 'desativada'}."
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_TOGGLED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "track_id": target_track.id,
                "enabled": target_track.enabled,
                "is_multi_track": line.is_multi_track,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "track_id": target_track.id,
        "enabled": target_track.enabled,
        "is_multi_track": line.is_multi_track,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/lines/tracks/primary")
@app.post("/api/script/lines/{line_id}/tracks/{track_id}/select")
def set_primary_voice_track(
    req: Optional[LineTrackPrimaryRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Definição de faixa principal '{target_track.label}' na fala de {line.speaker}")
    line.set_active_track(target_track.id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa {target_track.label} definida como principal na fala de {line.speaker}."
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_PRIMARY_SET",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "track_id": target_track.id,
                "active_track_id": line.active_track_id,
                "is_multi_track": line.is_multi_track,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "track_id": target_track.id,
        "active_track_id": line.active_track_id,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/lines/tracks/mode")
@app.post("/api/script/lines/{line_id}/mode")
def set_voice_track_mode(
    req: Optional[LineTrackModeRequest] = None,
    line_id: Optional[str] = None,
    take_mode: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    mode_val = (req.take_mode if req else None) or (req.mode if req else None) or take_mode or "SIMULTANEOUS"
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    state.push_undo(f"Alteração de modo de faixas na fala de {line.speaker}")
    is_multi = str(mode_val).upper() in ("SIMULTANEOUS", "LAYERS")
    line.is_multi_track = is_multi
    if not is_multi:
        active_id = line.active_track_id or (line.voice_tracks[0].id if line.voice_tracks else None)
        for t in line.voice_tracks:
            t.enabled = (t.id == active_id)
    else:
        for t in line.voice_tracks:
            t.enabled = True
    state.audio_engine.invalidate_mix_cache()
    spoken = (
        f"Modo de faixas alterado para Camadas Simultâneas ({len(line.voice_tracks)} ativas)."
        if is_multi
        else "Modo de faixas alterado para Take Exclusivo."
    )
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_MODE_CHANGED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "take_mode": line.take_mode,
                "is_multi_track": line.is_multi_track,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "take_mode": line.take_mode,
        "is_multi_track": line.is_multi_track,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


MIN_GAIN_DB = -60.0
MAX_GAIN_DB = 24.0


def _clamp_gain_db(val: float) -> float:
    return round(max(MIN_GAIN_DB, min(MAX_GAIN_DB, float(val))), 2)


def _ensure_cast_member(speaker_upper: str) -> VoiceCastMember:
    cast = state.project.voice_cast.get(speaker_upper)
    if not cast:
        found_k = next((k for k in state.project.voice_cast if k.upper() == speaker_upper), None)
        if found_k:
            cast = state.project.voice_cast[found_k]
        else:
            cast = VoiceCastMember(speaker=speaker_upper, voice_id="eleven-voice-1", voice_name="Adam")
            state.project.voice_cast[speaker_upper] = cast
    return cast


def _line_speakers_upper(ln: DialogueLine) -> List[str]:
    if getattr(ln, "speakers", None) and len(ln.speakers) > 0:
        return [s.strip().upper() for s in ln.speakers if s and s.strip()]
    raw = (ln.speaker or "").strip()
    if not raw:
        return ["NARRADOR"]
    parts = [p.strip().upper() for p in raw.split(",") if p.strip()]
    return parts if parts else [raw.upper()]


def _apply_gain_to_line_or_speaker(
    ln: DialogueLine,
    delta_db: Optional[float] = None,
    abs_gain_db: Optional[float] = None,
    target_speaker: Optional[str] = None,
    mark_explicit: bool = False,
) -> Tuple[float, float, bool]:
    """
    Aplica delta_db ou abs_gain_db a uma fala (ou à VoiceTrack específica de target_speaker em uma fala de coro).
    Retorna (old_gain_db, new_gain_db, changed).
    """
    spks = _line_speakers_upper(ln)
    is_chorus = len(spks) > 1
    tgt_spk = target_speaker.strip().upper() if target_speaker else None

    if is_chorus and tgt_spk:
        # Atualiza apenas as faixas desse personagem dentro da fala de coro
        matched_tracks = [
            t for t in ln.voice_tracks if (t.speaker or "").strip().upper() == tgt_spk
        ]
        if matched_tracks:
            old_g = float(matched_tracks[0].gain_db)
            changed_any = False
            new_g = old_g
            for t in matched_tracks:
                t_old = float(t.gain_db)
                t_new = _clamp_gain_db(abs_gain_db if abs_gain_db is not None else (t_old + float(delta_db or 0.0)))
                if abs(t_new - t_old) > 1e-4:
                    changed_any = True
                t.gain_db = t_new
                if mark_explicit:
                    t.spatial_explicitly_set = True
                new_g = t_new
            ln.gain_db = new_g
            ln.last_generated_speaker = tgt_spk
            if mark_explicit:
                ln.spatial_explicitly_set = True
            return old_g, new_g, changed_any
        return float(ln.gain_db), float(ln.gain_db), False

    # Fala solo ou ajuste de todas as faixas da fala atual
    old_g = float(ln.gain_db)
    if ln.voice_tracks:
        active_trk = ln.get_active_track() or ln.voice_tracks[0]
        old_g = float(active_trk.gain_db if active_trk is not None else ln.gain_db)
    new_g = _clamp_gain_db(abs_gain_db if abs_gain_db is not None else (old_g + float(delta_db or 0.0)))
    changed = abs(new_g - old_g) > 1e-4
    ln.gain_db = new_g
    if mark_explicit:
        ln.spatial_explicitly_set = True
    for t in ln.voice_tracks:
        t_old = float(t.gain_db)
        t_new = _clamp_gain_db(abs_gain_db if abs_gain_db is not None else (t_old + float(delta_db or 0.0)))
        if abs(t_new - t_old) > 1e-4:
            changed = True
        t.gain_db = t_new
        if mark_explicit:
            t.spatial_explicitly_set = True
    return old_g, new_g, changed


@app.post("/api/lines/tracks/gain")
def set_voice_track_gain(req: LineTrackGainRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    target_track = None
    if req.track_id:
        target_track = next((t for t in line.voice_tracks if t.id == req.track_id), None)
    if not target_track and req.speaker:
        req_spk = req.speaker.strip().upper()
        target_track = next((t for t in line.voice_tracks if t.speaker and t.speaker.strip().upper() == req_spk), None)
    if not target_track and line.voice_tracks and not req.speaker:
        target_track = line.voice_tracks[0]
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}

    old_gain = float(target_track.gain_db)
    if req.gain_db is not None:
        new_gain = _clamp_gain_db(req.gain_db)
    elif req.delta_db is not None:
        new_gain = _clamp_gain_db(old_gain + float(req.delta_db))
    else:
        new_gain = old_gain

    hit_max = (req.delta_db is not None and req.delta_db > 0 and new_gain >= MAX_GAIN_DB and old_gain >= MAX_GAIN_DB) or (
        req.gain_db is not None and float(req.gain_db) >= MAX_GAIN_DB and new_gain >= MAX_GAIN_DB and old_gain >= MAX_GAIN_DB
    )
    hit_min = (req.delta_db is not None and req.delta_db < 0 and new_gain <= MIN_GAIN_DB and old_gain <= MIN_GAIN_DB) or (
        req.gain_db is not None and float(req.gain_db) <= MIN_GAIN_DB and new_gain <= MIN_GAIN_DB and old_gain <= MIN_GAIN_DB
    )
    just_reached_max = new_gain >= MAX_GAIN_DB and (req.delta_db is not None and req.delta_db > 0)
    just_reached_min = new_gain <= MIN_GAIN_DB and (req.delta_db is not None and req.delta_db < 0)
    hit_limit = bool(hit_max or hit_min or just_reached_max or just_reached_min)
    limit_spoken = ""
    if hit_max or just_reached_max:
        limit_spoken = f"Limite máximo de volume atingido (+{MAX_GAIN_DB:.1f} dB)."
    elif hit_min or just_reached_min:
        limit_spoken = f"Limite mínimo de volume atingido ({MIN_GAIN_DB:.1f} dB)."

    changed = abs(new_gain - old_gain) > 1e-4
    target_spk = (req.speaker or target_track.speaker or line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()

    if changed or (req.line_ids and len(req.line_ids) > 1):
        state.push_undo(f"Ajuste de volume da faixa '{target_track.label}' na fala de {line.speaker}")

    target_track.gain_db = new_gain
    target_track.spatial_explicitly_set = True
    primary_spk = (line.speakers[0] if line.speakers else line.speaker)
    primary_spk = primary_spk.strip().upper() if primary_spk else ""
    last_spk = line.last_generated_speaker.strip().upper() if line.last_generated_speaker else ""
    if target_track.id == line.active_track_id or len(line.voice_tracks) == 1 or target_spk == primary_spk or (last_spk and target_spk == last_spk):
        line.gain_db = target_track.gain_db
        line.spatial_explicitly_set = True

    # Se houver múltiplas falas selecionadas no Shift+L, propaga o delta para as outras falas da seleção
    if req.line_ids and len(req.line_ids) > 1:
        eff_delta = new_gain - old_gain if req.delta_db is None else float(req.delta_db)
        sel_set = {lid for lid in req.line_ids if lid and lid != line.id}
        for act in state.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id in sel_set:
                        _apply_gain_to_line_or_speaker(
                            ln,
                            delta_db=eff_delta if req.gain_db is None else None,
                            abs_gain_db=new_gain if req.gain_db is not None else None,
                            target_speaker=target_spk if len(_line_speakers_upper(ln)) > 1 else None,
                            mark_explicit=True,
                        )

    cast = _ensure_cast_member(target_spk)
    cast.gain_db = target_track.gain_db

    _PEAKS_CACHE.clear()
    state.audio_engine.invalidate_mix_cache()
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        state.audio_engine.refresh_active_playback_or_preview(
            state.project,
            line_id=line.id,
            track_id=target_track.id,
        )

    spoken = limit_spoken or f"Volume da faixa {target_track.label} do personagem {target_spk}: {target_track.gain_db:.1f} dB."
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_PARAMS_UPDATED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "track_id": target_track.id,
                "gain_db": target_track.gain_db,
                "volume": target_track.volume,
                "speaker": target_spk,
                "hit_limit": hit_limit,
            },
        }
    )
    if changed:
        state.auto_save()
    return {
        "ok": True,
        "track_id": target_track.id,
        "gain_db": target_track.gain_db,
        "volume": target_track.volume,
        "hit_limit": hit_limit,
        "limit_spoken": limit_spoken,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/script/adjust-volume")
def adjust_script_volume(req: ScriptAdjustVolumeRequest) -> Dict[str, Any]:
    """
    Ajuste inteligente de volume por escopo contextual (Alt+ArrowUp / Alt+ArrowDown ou Paleta '/'):
    1. WORD_CLIP: seleção de um subconjunto de palavras dentro de uma única fala -> Clip Gain cirúrgico no WAV.
    2. SINGLE_LINE: seleção de todas as palavras de uma única fala (Home -> Shift+End), OU cursor sem seleção
       sobre uma fala coletiva/coro (ajusta a faixa do personagem focado via C ou a fala de coro atual).
    3. SELECTED_LINES: seleção de 1 ou mais falas inteiras (Shift+ArrowUp/Down) -> aplica delta preservando diferenças relativas.
    4. CHARACTER: sem seleção ativa sobre fala solo (ou personagem explícito) -> aplica delta em todas as falas solo
       daquele personagem no projeto E na VoiceTrack individual dele dentro de falas em coro, além de voice_cast[speaker].
    """
    target_line_id = req.line_id or state.project.selected_line_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, target_line_id or "")
    if line is None and state.project.acts and state.project.acts[0].scenes and state.project.acts[0].scenes[0].lines:
        line = state.project.acts[0].scenes[0].lines[0]
    if line is None and not req.speaker:
        return {"ok": False, "spoken": "Nenhuma fala encontrada para ajuste de volume.", "project": state.project.model_dump()}

    delta_db = float(req.delta_db) if req.delta_db is not None else None
    abs_gain_db = float(req.gain_db) if req.gain_db is not None else None
    if delta_db is None and abs_gain_db is None:
        delta_db = 1.0

    sel_kind = (req.selection_kind or "none").strip().lower()

    # 1. Verifica escopo de seleção de palavras (WORD_CLIP vs SINGLE_LINE se cobrir todas as palavras da fala)
    if sel_kind == "words" and line is not None and req.start_word_id and req.end_word_id and line.words:
        w_ids = [w.id for w in line.words]
        if req.start_word_id in w_ids and req.end_word_id in w_ids:
            ia = w_ids.index(req.start_word_id)
            ib = w_ids.index(req.end_word_id)
            if ia > ib:
                ia, ib = ib, ia
            is_all_words_of_line = (ia == 0 and ib >= len(w_ids) - 1)
            if not is_all_words_of_line:
                eff_delta = delta_db if delta_db is not None else (float(abs_gain_db or 0.0) - float(line.gain_db))
                state.push_undo(f"Clip Gain ({eff_delta:+.1f} dB) em palavras da fala de {line.speaker}")
                clip_res = state.audio_engine.apply_word_selection_clip_gain(
                    state.project,
                    line_id=line.id,
                    start_word_id=w_ids[ia],
                    end_word_id=w_ids[ib],
                    delta_db=eff_delta,
                )
                _PEAKS_CACHE.clear()
                preview_info = {}
                if req.auto_preview or state.audio_engine.is_timeline_playing():
                    preview_info = state.audio_engine.refresh_active_playback_or_preview(
                        state.project,
                        line_id=line.id,
                        start_word_id=w_ids[ia],
                        end_word_id=w_ids[ib],
                    )
                state.telemetry.record_event(
                    {
                        "category": "VOLUME_ADJUSTED",
                        "source": "BACKEND",
                        "active_panel": req.active_panel,
                        "cursor_ms": state.project.cursor_ms,
                        "summary": clip_res.get("spoken", "Clip Gain aplicado."),
                        "details": {
                            "scope": "WORD_CLIP",
                            "line_id": line.id,
                            "start_word_id": w_ids[ia],
                            "end_word_id": w_ids[ib],
                            "delta_db": eff_delta,
                            "preview_mode": preview_info.get("mode"),
                        },
                    }
                )
                state.auto_save()
                return {
                    **clip_res,
                    "hit_limit": False,
                    "limit_spoken": "",
                    "preview": preview_info,
                    "project": state.project.model_dump(),
                }
            else:
                # Todas as palavras da fala foram selecionadas (Home -> Shift+End): trata como SINGLE_LINE
                sel_kind = "single_line"

    # 2. Escopo SELECTED_LINES (Shift+ArrowUp/Down)
    if sel_kind == "lines" and req.line_ids:
        sel_ids = [lid for lid in req.line_ids if lid]
        target_lines: List[DialogueLine] = []
        for act in state.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id in sel_ids:
                        target_lines.append(ln)
        if not target_lines and line is not None:
            target_lines = [line]

        # Verifica primeiro se alguma linha mudará de valor (evita push_undo duplicado no teto/piso)
        preview_changes = []
        for ln in target_lines:
            cur_g = float(ln.gain_db)
            nxt_g = _clamp_gain_db(abs_gain_db if abs_gain_db is not None else (cur_g + float(delta_db or 0.0)))
            preview_changes.append((cur_g, nxt_g, abs(nxt_g - cur_g) > 1e-4))

        any_changed = any(c for _, _, c in preview_changes)
        if any_changed:
            state.push_undo(f"Ajuste de volume em {len(target_lines)} fala(s) selecionada(s)")

        new_gains: List[float] = []
        for ln in target_lines:
            _, ng, _ = _apply_gain_to_line_or_speaker(
                ln,
                delta_db=delta_db,
                abs_gain_db=abs_gain_db,
                target_speaker=None,
                mark_explicit=True,
            )
            new_gains.append(ng)

        ref_gain = new_gains[0] if new_gains else (float(line.gain_db) if line else 0.0)
        hit_max = any(ng >= MAX_GAIN_DB for ng in new_gains) and (
            (delta_db is not None and delta_db > 0) or (abs_gain_db is not None and abs_gain_db >= MAX_GAIN_DB)
        )
        hit_min = any(ng <= MIN_GAIN_DB for ng in new_gains) and (
            (delta_db is not None and delta_db < 0) or (abs_gain_db is not None and abs_gain_db <= MIN_GAIN_DB)
        )
        hit_limit = bool(hit_max or hit_min)
        limit_spoken = (
            f"Limite máximo de volume atingido (+{MAX_GAIN_DB:.1f} dB)."
            if hit_max
            else (f"Limite mínimo de volume atingido ({MIN_GAIN_DB:.1f} dB)." if hit_min else "")
        )

        _PEAKS_CACHE.clear()
        state.audio_engine.invalidate_mix_cache()
        preview_info = {}
        if req.auto_preview or state.audio_engine.is_timeline_playing():
            preview_info = state.audio_engine.refresh_active_playback_or_preview(
                state.project,
                line_id=line.id if line else (target_lines[0].id if target_lines else None),
                word_id=req.word_id,
            )

        spoken = limit_spoken or f"Volume ajustado em {len(target_lines)} fala(s) selecionada(s) ({ref_gain:+.1f} dB)."
        state.telemetry.record_event(
            {
                "category": "VOLUME_ADJUSTED",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": spoken,
                "details": {
                    "scope": "SELECTED_LINES",
                    "line_ids": [ln.id for ln in target_lines],
                    "modified_count": len(target_lines),
                    "delta_db": delta_db,
                    "gain_db": ref_gain,
                    "hit_limit": hit_limit,
                    "preview_mode": preview_info.get("mode"),
                },
            }
        )
        if any_changed:
            state.auto_save()
        return {
            "ok": True,
            "scope": "SELECTED_LINES",
            "modified_count": len(target_lines),
            "line_ids": [ln.id for ln in target_lines],
            "gain_db": ref_gain,
            "hit_limit": hit_limit,
            "limit_spoken": limit_spoken,
            "preview": preview_info,
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

    # 3. Escopo SINGLE_LINE:
    # - Seleção de todas as palavras da fala (Home -> Shift+End)
    # - Ou cursor sobre uma fala coletiva/coro sem seleção e sem speaker explícito global
    line_spks = _line_speakers_upper(line) if line is not None else []
    is_chorus_line = len(line_spks) > 1
    if line is not None and (sel_kind == "single_line" or (is_chorus_line and not req.speaker)):
        focused_chorus_spk: Optional[str] = None
        if is_chorus_line and line.last_generated_speaker:
            cand_spk = line.last_generated_speaker.strip().upper()
            if cand_spk in line_spks and any((t.speaker or "").strip().upper() == cand_spk for t in line.voice_tracks):
                focused_chorus_spk = cand_spk

        # Simula antes para saber se houve mudança real
        if focused_chorus_spk:
            trk_match = next(
                (t for t in line.voice_tracks if (t.speaker or "").strip().upper() == focused_chorus_spk),
                None,
            )
            cur_g = float(trk_match.gain_db if trk_match else line.gain_db)
        else:
            cur_g = float(line.gain_db)
        nxt_g = _clamp_gain_db(abs_gain_db if abs_gain_db is not None else (cur_g + float(delta_db or 0.0)))
        will_change = abs(nxt_g - cur_g) > 1e-4
        if will_change:
            state.push_undo(f"Ajuste de volume na fala de {line.speaker}")

        old_g, new_g, changed = _apply_gain_to_line_or_speaker(
            line,
            delta_db=delta_db,
            abs_gain_db=abs_gain_db,
            target_speaker=focused_chorus_spk,
            mark_explicit=True,
        )
        hit_max = new_g >= MAX_GAIN_DB and (
            (delta_db is not None and delta_db > 0) or (abs_gain_db is not None and abs_gain_db >= MAX_GAIN_DB)
        )
        hit_min = new_g <= MIN_GAIN_DB and (
            (delta_db is not None and delta_db < 0) or (abs_gain_db is not None and abs_gain_db <= MIN_GAIN_DB)
        )
        hit_limit = bool(hit_max or hit_min)
        limit_spoken = (
            f"Limite máximo de volume atingido (+{MAX_GAIN_DB:.1f} dB)."
            if hit_max
            else (f"Limite mínimo de volume atingido ({MIN_GAIN_DB:.1f} dB)." if hit_min else "")
        )

        _PEAKS_CACHE.clear()
        state.audio_engine.invalidate_mix_cache()
        preview_info = {}
        if req.auto_preview or state.audio_engine.is_timeline_playing():
            preview_info = state.audio_engine.refresh_active_playback_or_preview(
                state.project,
                line_id=line.id,
                word_id=req.word_id,
            )

        target_label = focused_chorus_spk or line.speaker
        spoken = limit_spoken or f"Volume da fala de {target_label}: {new_g:+.1f} dB."
        state.telemetry.record_event(
            {
                "category": "VOLUME_ADJUSTED",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": spoken,
                "details": {
                    "scope": "SINGLE_LINE",
                    "line_id": line.id,
                    "speaker": target_label,
                    "old_gain_db": old_g,
                    "gain_db": new_g,
                    "delta_db": delta_db,
                    "hit_limit": hit_limit,
                    "preview_mode": preview_info.get("mode"),
                },
            }
        )
        if changed:
            state.auto_save()
        return {
            "ok": True,
            "scope": "SINGLE_LINE",
            "modified_count": 1,
            "line_id": line.id,
            "speaker": target_label,
            "gain_db": new_g,
            "hit_limit": hit_limit,
            "limit_spoken": limit_spoken,
            "preview": preview_info,
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

    # 4. Escopo CHARACTER (sem seleção sobre fala solo, ou speaker explícito na paleta '/volume raimunda +3db')
    target_spk = (
        req.speaker
        or (line.last_generated_speaker if line else None)
        or (line_spks[0] if line_spks else (line.speaker if line else "NARRADOR"))
    ).strip().upper()

    cast = _ensure_cast_member(target_spk)
    if line is not None and target_spk in line_spks:
        if len(line_spks) > 1:
            trk_cur = next((t for t in line.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
            old_cast_gain = float(trk_cur.gain_db if trk_cur is not None else line.gain_db)
        else:
            old_cast_gain = float(line.gain_db)
    else:
        old_cast_gain = float(cast.gain_db)

    # Coleta todas as falas do projeto que pertencem a target_spk (solo ou faixa dentro de coro)
    matching_lines: List[Tuple[DialogueLine, bool]] = []
    for act in state.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                spks = _line_speakers_upper(ln)
                if len(spks) == 1 and spks[0] == target_spk:
                    matching_lines.append((ln, False))
                elif len(spks) > 1 and (
                    target_spk in spks
                    or any((t.speaker or "").strip().upper() == target_spk for t in ln.voice_tracks)
                ):
                    matching_lines.append((ln, True))

    # Verifica se haverá mudança real em alguma fala ou no cast
    will_change_any = False
    new_cast_gain = _clamp_gain_db(
        abs_gain_db if abs_gain_db is not None else (float(cast.gain_db) + float(delta_db or 0.0))
    )
    if abs(new_cast_gain - float(cast.gain_db)) > 1e-4:
        will_change_any = True
    for ln, is_ch in matching_lines:
        if is_ch:
            for t in ln.voice_tracks:
                if (t.speaker or "").strip().upper() == target_spk:
                    tn = _clamp_gain_db(
                        abs_gain_db if abs_gain_db is not None else (float(t.gain_db) + float(delta_db or 0.0))
                    )
                    if abs(tn - float(t.gain_db)) > 1e-4:
                        will_change_any = True
        else:
            ln_n = _clamp_gain_db(
                abs_gain_db if abs_gain_db is not None else (float(ln.gain_db) + float(delta_db or 0.0))
            )
            if abs(ln_n - float(ln.gain_db)) > 1e-4:
                will_change_any = True

    if will_change_any:
        state.push_undo(f"Ajuste de volume do personagem {target_spk}")

    modified_lines_count = 0
    modified_chorus_tracks_count = 0
    observed_gains: List[float] = []

    for ln, is_ch in matching_lines:
        if is_ch:
            _, ng, chg = _apply_gain_to_line_or_speaker(
                ln,
                delta_db=delta_db,
                abs_gain_db=abs_gain_db,
                target_speaker=target_spk,
                mark_explicit=False,
            )
            if any((t.speaker or "").strip().upper() == target_spk for t in ln.voice_tracks):
                modified_chorus_tracks_count += 1
                observed_gains.append(ng)
        else:
            _, ng, chg = _apply_gain_to_line_or_speaker(
                ln,
                delta_db=delta_db,
                abs_gain_db=abs_gain_db,
                target_speaker=None,
                mark_explicit=False,
            )
            modified_lines_count += 1
            observed_gains.append(ng)

    cur_line_spks = _line_speakers_upper(line) if line is not None else []
    if line is not None and target_spk in cur_line_spks:
        if len(cur_line_spks) > 1:
            trk_ref = next((t for t in line.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
            if trk_ref is not None:
                ref_gain = float(trk_ref.gain_db)
                line.gain_db = ref_gain
            elif observed_gains:
                ref_gain = float(observed_gains[0])
            else:
                ref_gain = float(line.gain_db)
        else:
            ref_gain = float(line.gain_db)
    elif observed_gains:
        ref_gain = float(observed_gains[0])
    else:
        ref_gain = new_cast_gain

    cast.gain_db = ref_gain

    all_checked = observed_gains if observed_gains else [ref_gain]
    hit_max = any(g >= MAX_GAIN_DB for g in all_checked) and (
        (delta_db is not None and delta_db > 0) or (abs_gain_db is not None and abs_gain_db >= MAX_GAIN_DB)
    )
    hit_min = any(g <= MIN_GAIN_DB for g in all_checked) and (
        (delta_db is not None and delta_db < 0) or (abs_gain_db is not None and abs_gain_db <= MIN_GAIN_DB)
    )
    hit_limit = bool(hit_max or hit_min)
    limit_spoken = (
        f"Limite máximo de volume atingido (+{MAX_GAIN_DB:.1f} dB)."
        if hit_max
        else (f"Limite mínimo de volume atingido ({MIN_GAIN_DB:.1f} dB)." if hit_min else "")
    )

    _PEAKS_CACHE.clear()
    state.audio_engine.invalidate_mix_cache()
    preview_info = {}
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        preview_line_id = line.id if line is not None else (matching_lines[0][0].id if matching_lines else None)
        preview_info = state.audio_engine.refresh_active_playback_or_preview(
            state.project,
            line_id=preview_line_id,
            word_id=req.word_id,
        )

    total_touched = modified_lines_count + modified_chorus_tracks_count
    spoken = limit_spoken or (
        f"Volume do personagem {target_spk}: {ref_gain:+.1f} dB "
        f"(aplicado em {modified_lines_count} fala(s) solo"
        + (f" e {modified_chorus_tracks_count} faixa(s) de coro)." if modified_chorus_tracks_count else ").")
    )
    state.telemetry.record_event(
        {
            "category": "VOLUME_ADJUSTED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scope": "CHARACTER",
                "speaker": target_spk,
                "old_gain_db": old_cast_gain,
                "gain_db": ref_gain,
                "delta_db": delta_db,
                "modified_solo_lines": modified_lines_count,
                "modified_chorus_tracks": modified_chorus_tracks_count,
                "hit_limit": hit_limit,
                "preview_mode": preview_info.get("mode"),
            },
        }
    )
    if will_change_any:
        state.auto_save()
    return {
        "ok": True,
        "scope": "CHARACTER",
        "speaker": target_spk,
        "gain_db": ref_gain,
        "modified_count": total_touched,
        "modified_solo_lines": modified_lines_count,
        "modified_chorus_tracks": modified_chorus_tracks_count,
        "hit_limit": hit_limit,
        "limit_spoken": limit_spoken,
        "preview": preview_info,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


def _apply_pan_to_line_track(ln: DialogueLine, trk: VoiceTrack, new_pan: float, mark_explicit: bool = True) -> None:
    trk.pan = round(max(-1.0, min(1.0, float(new_pan))), 2)
    if mark_explicit:
        trk.spatial_explicitly_set = True
    primary_spk = (ln.speakers[0] if ln.speakers else ln.speaker)
    primary_spk = primary_spk.strip().upper() if primary_spk else ""
    last_spk = ln.last_generated_speaker.strip().upper() if ln.last_generated_speaker else ""
    trk_spk = (trk.speaker or "").strip().upper()
    if trk.id == ln.active_track_id or len(ln.voice_tracks) == 1 or trk_spk == primary_spk or (last_spk and trk_spk == last_spk):
        ln.pan = trk.pan
        if mark_explicit:
            ln.spatial_explicitly_set = True


def _resolve_spread_width(line: DialogueLine, spread_mode: str) -> Tuple[float, str]:
    cycle = [(0.45, "Palco Confortável (±45% Esq/Dir)"), (0.75, "Palco Amplo (±75% Esq/Dir)"), (-0.45, "Palco Invertido (±45% Dir/Esq)"), (0.0, "Centro (0%)")]
    mode_up = str(spread_mode or "CYCLE").strip().upper()
    fixed_map = {"STAGE_45": cycle[0], "STAGE_75": cycle[1], "INV_45": cycle[2], "CENTER": cycle[3]}
    if mode_up in fixed_map:
        return fixed_map[mode_up]
    enabled = [t for t in (line.voice_tracks or []) if t.enabled]
    cur_w = float(enabled[-1].pan) if len(enabled) >= 2 else 0.0
    cur_idx = next((i for i, (w, _) in enumerate(cycle) if abs(cur_w - w) <= 0.05), -1)
    step = -1 if mode_up == "CYCLE_REV" else 1
    next_idx = (len(cycle) - 1 if cur_idx < 0 else (cur_idx + step) % len(cycle)) if step < 0 else ((cur_idx + 1) % len(cycle))
    return cycle[next_idx]


@app.post("/api/lines/tracks/pan")
def set_voice_track_pan(req: LineTrackPanRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}

    should_update_cast = (
        bool(req.update_cast) if req.update_cast is not None else (req.spread_mode is None)
    )
    sel_ids = [lid for lid in (req.line_ids or []) if lid]
    if line.id not in sel_ids:
        sel_ids.insert(0, line.id)

    if req.spread_mode:
        width, mode_lbl = _resolve_spread_width(line, req.spread_mode)
        state.push_undo(f"Espalhamento estéreo ({mode_lbl}) na fala de {line.speaker}")
        touched_lines: List[DialogueLine] = []
        for lid in sel_ids:
            _, ln_item = state.elevenlabs._find_line_and_scene(state.project, lid)
            if ln_item is None:
                continue
            enabled_trks = [t for t in ln_item.voice_tracks if t.enabled] or list(ln_item.voice_tracks)
            n_trks = len(enabled_trks)
            for idx_t, trk_item in enumerate(enabled_trks):
                if abs(width) <= 1e-4 or n_trks < 2:
                    t_pan = 0.0
                else:
                    ratio = (2.0 * idx_t / float(n_trks - 1)) - 1.0
                    t_pan = round(width * ratio, 2)
                _apply_pan_to_line_track(ln_item, trk_item, t_pan, mark_explicit=True)
            touched_lines.append(ln_item)

        state.audio_engine.invalidate_mix_cache()
        if req.auto_preview or state.audio_engine.is_timeline_playing():
            state.audio_engine.refresh_active_playback_or_preview(state.project, line_id=line.id)

        primary_enabled = [t for t in line.voice_tracks if t.enabled] or list(line.voice_tracks)
        pos_parts = [
            f"{(t.speaker or t.label)} ({'Centro' if t.pan == 0 else (f'{abs(int(round(t.pan * 100)))}% Esq' if t.pan < 0 else f'{int(round(t.pan * 100))}% Dir')})"
            for t in primary_enabled
        ]
        batch_suffix = f" em {len(touched_lines)} falas" if len(touched_lines) > 1 else ""
        spoken = f"{mode_lbl} aplicado{batch_suffix}: {', '.join(pos_parts)}."
        state.telemetry.record_event(
            {
                "category": "VOICE_TRACK_PARAMS_UPDATED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": line.start_ms,
                "summary": spoken,
                "details": {"line_id": line.id, "line_ids": sel_ids, "spread_mode": req.spread_mode, "width": width},
            }
        )
        state.auto_save()
        return {
            "ok": True,
            "spread_mode": req.spread_mode,
            "width": width,
            "hit_limit": False,
            "limit_spoken": "",
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

    target_track = None
    if req.track_id:
        target_track = next((t for t in line.voice_tracks if t.id == req.track_id), None)
    if not target_track and req.speaker:
        req_spk = req.speaker.strip().upper()
        target_track = next((t for t in line.voice_tracks if t.speaker and t.speaker.strip().upper() == req_spk), None)
    if not target_track and line.voice_tracks and not req.speaker:
        target_track = line.voice_tracks[0]
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}

    old_pan = round(float(target_track.pan or 0.0), 2)
    if req.pan is not None:
        new_pan = round(max(-1.0, min(1.0, float(req.pan))), 2)
    elif req.delta_pan is not None:
        new_pan = round(max(-1.0, min(1.0, old_pan + float(req.delta_pan))), 2)
    else:
        new_pan = old_pan

    hit_left = bool((req.delta_pan is not None and req.delta_pan < 0 and new_pan <= -1.0) or (req.pan is not None and float(req.pan) <= -1.0 and new_pan <= -1.0))
    hit_right = bool((req.delta_pan is not None and req.delta_pan > 0 and new_pan >= 1.0) or (req.pan is not None and float(req.pan) >= 1.0 and new_pan >= 1.0))
    hit_center = bool(req.delta_pan is not None and abs(new_pan) < 1e-4 and abs(old_pan) > 1e-4)
    hit_limit = bool(hit_left or hit_right or hit_center)
    limit_spoken = (
        "Limite máximo à esquerda atingido (100% Esquerda)."
        if hit_left
        else ("Limite máximo à direita atingido (100% Direita)." if hit_right else ("Centro (0%)." if hit_center else ""))
    )

    state.push_undo(f"Ajuste de pan da faixa '{target_track.label}' na fala de {line.speaker}")
    _apply_pan_to_line_track(line, target_track, new_pan, mark_explicit=True)

    target_spk = (req.speaker or target_track.speaker or line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()
    trk_idx_in_line = next((i for i, t in enumerate(line.voice_tracks) if t.id == target_track.id), 0)
    for lid in sel_ids:
        if lid == line.id:
            continue
        _, other_ln = state.elevenlabs._find_line_and_scene(state.project, lid)
        if other_ln is None or not other_ln.voice_tracks:
            continue
        other_trk = next((t for t in other_ln.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
        if other_trk is None and trk_idx_in_line < len(other_ln.voice_tracks):
            other_trk = other_ln.voice_tracks[trk_idx_in_line]
        if other_trk is not None:
            o_pan = new_pan if req.pan is not None else round(max(-1.0, min(1.0, float(other_trk.pan or 0.0) + float(req.delta_pan or 0.0))), 2)
            _apply_pan_to_line_track(other_ln, other_trk, o_pan, mark_explicit=True)

    if should_update_cast:
        cast = state.project.voice_cast.get(target_spk)
        if not cast:
            found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
            else:
                cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                state.project.voice_cast[target_spk] = cast
        if cast:
            cast.pan = target_track.pan

    state.audio_engine.invalidate_mix_cache()
    if req.auto_preview or state.audio_engine.is_timeline_playing():
        state.audio_engine.refresh_active_playback_or_preview(
            state.project, line_id=line.id, track_id=target_track.id
        )

    spoken = limit_spoken or f"Pan da faixa {target_track.label} do personagem {target_spk}: {target_track.pan:+.2f}."
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_PARAMS_UPDATED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "track_id": target_track.id,
                "pan": target_track.pan,
                "speaker": target_spk,
                "hit_limit": hit_limit,
                "update_cast": should_update_cast,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "track_id": target_track.id,
        "pan": target_track.pan,
        "hit_limit": hit_limit,
        "limit_spoken": limit_spoken,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/lines/tracks/delete")
@app.delete("/api/script/lines/{line_id}/tracks/{track_id}")
def delete_voice_track(
    req: Optional[LineTrackDeleteRequest] = None,
    line_id: Optional[str] = None,
    track_id: Optional[str] = None,
) -> Dict[str, Any]:
    lid = (req.line_id if req else None) or line_id
    tid = (req.track_id if req else None) or track_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, lid or "")
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "project": state.project.model_dump()}
    if len(line.voice_tracks) <= 1:
        return {
            "ok": False,
            "spoken": "Não é possível excluir a única faixa de voz da fala.",
            "project": state.project.model_dump(),
        }
    target_track = next((t for t in line.voice_tracks if t.id == tid), None)
    if not target_track:
        return {"ok": False, "spoken": "Faixa não encontrada.", "project": state.project.model_dump()}
    track_label = target_track.label
    state.push_undo(f"Exclusão da faixa de voz '{track_label}' na fala de {line.speaker}")
    line.remove_voice_track(target_track.id)
    state.audio_engine.invalidate_mix_cache()
    spoken = f"Faixa de voz {track_label} removida da fala de {line.speaker}."
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_REMOVED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": spoken,
            "details": {
                "line_id": line.id,
                "track_id": tid,
                "remaining_tracks": len(line.voice_tracks),
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "track_id": tid,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/lines/tracks/preview")
def preview_voice_track(req: LineTrackPreviewRequest) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, req.line_id)
    if not line:
        return {"ok": False, "spoken": ""}
    target_track = next((t for t in line.voice_tracks if t.id == req.track_id), None)
    if not target_track:
        return {"ok": False, "spoken": ""}
    track_audio = target_track.audio_file_path or getattr(target_track, "audio_path", None)
    if track_audio:
        raw = state.audio_engine._load_wav_cached(track_audio)
        if raw is not None and raw.size > 0:
            raw = np.nan_to_num(raw, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
            track_chain = getattr(target_track, "fx_chain", None) or getattr(line, "fx_chain", None) or []
            if track_chain:
                res = state.audio_engine.vst_host.process_chain_with_auto_gain(raw, track_chain)
                raw = res[0] if isinstance(res, tuple) else res
            preset = resolve_effective_spatial_preset(target_track.spatial_preset or line.spatial_preset, track_chain)
            sig = state.audio_engine.painter.apply_spatial_preset(
                raw, preset, target_track.pan, target_track.gain_db
            )
            state.audio_engine._play_buffer_nonblocking(sig)
    state.telemetry.record_event(
        {
            "category": "VOICE_TRACK_PREVIEW",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": line.start_ms,
            "summary": f"Prévia solo da faixa {target_track.label} em silêncio de NVDA",
            "details": {"line_id": line.id, "track_id": target_track.id},
        }
    )
    # Silêncio no leitor de telas para escuta crítica cirúrgica (Regra 2 AGENTS.md)
    return {"ok": True, "spoken": "", "playing": True, "track_id": target_track.id}


@app.post("/api/lines/align-chorus")
def align_line_chorus(req: LineChorusAlignRequest) -> Dict[str, Any]:
    target_line_id = req.line_id or state.project.selected_line_id
    _, line = state.elevenlabs._find_line_and_scene(state.project, target_line_id or "")
    spk_label = line.speaker if line else (target_line_id or "fala")
    saved_redo = state.push_undo(f"Alinhamento de coro na fala de {spk_label}")
    res = state.audio_engine.align_multi_track_chorus(
        state.project,
        line_id=target_line_id,
        technique=req.technique,
        direction=req.direction,
        start_word_id=req.start_word_id,
        end_word_id=req.end_word_id,
        auto_play=req.auto_play,
    )
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Alinhamento de coro recusado: {res.get('spoken', '')}",
                "details": {
                    "line_id": target_line_id,
                    "technique": req.technique,
                    "start_word_id": req.start_word_id,
                    "end_word_id": req.end_word_id,
                },
            }
        )
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event(
        {
            "category": "CHORUS_ALIGNED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Alinhamento de coro aplicado."),
            "details": {
                "line_id": res.get("line_id"),
                "technique": res.get("technique"),
                "scope": res.get("scope"),
                "group_count": res.get("group_count"),
                "track_count": res.get("track_count"),
                "start_word_id": req.start_word_id,
                "end_word_id": req.end_word_id,
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@app.get("/api/lines/{line_id}/tracks")
@app.get("/api/script/lines/{line_id}/tracks")
def get_line_tracks(line_id: str) -> Dict[str, Any]:
    _, line = state.elevenlabs._find_line_and_scene(state.project, line_id)
    if not line:
        return {"ok": False, "spoken": "Fala não encontrada.", "tracks": []}
    return {
        "ok": True,
        "line_id": line.id,
        "speaker": line.speaker,
        "is_multi_track": line.is_multi_track,
        "take_mode": line.take_mode,
        "active_track_id": line.active_track_id,
        "tracks": [t.model_dump() for t in line.voice_tracks],
    }


_PEAKS_CACHE: Dict[Tuple[Any, ...], List[List[float]]] = {}
_PEAKS_CACHE_MAX = 128
_PEAKS_CACHE_LOCK = threading.RLock()


def _compute_line_peaks(sources: List[Tuple[str, int]], buckets: int) -> Optional[Tuple[List[List[float]], int]]:
    """Composição mono das faixas (respeitando time_offset_ms) -> [[min, max], ...] em float32 [-1, 1]."""
    loaded: List[Tuple[np.ndarray, int]] = []
    total = 0
    for path, offset_ms in sources:
        sig = state.audio_engine._load_wav_cached(path)
        if sig is None or sig.shape[0] == 0:
            continue
        mono = np.asarray(sig, dtype=np.float32)
        mono = mono.mean(axis=1) if mono.ndim > 1 else mono
        mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
        off = max(0, int(state.audio_engine.sr * (offset_ms / 1000.0)))
        loaded.append((mono, off))
        total = max(total, off + mono.shape[0])
    if not loaded or total <= 0:
        return None
    comp = np.zeros(total, dtype=np.float32)
    for mono, off in loaded:
        comp[off : off + mono.shape[0]] += mono
    comp = np.clip(comp, -1.0, 1.0)
    edges = np.linspace(0, total, buckets + 1).astype(np.int64)
    peaks: List[List[float]] = []
    for b in range(buckets):
        a, z = int(edges[b]), int(edges[b + 1])
        if z <= a:
            z = min(total, a + 1)
        chunk = comp[a:z]
        if chunk.size == 0:
            peaks.append([0.0, 0.0])
            continue
        peaks.append([round(float(chunk.min()), 4), round(float(chunk.max()), 4)])
    duration_ms = int(total * 1000.0 / state.audio_engine.sr)
    return peaks, duration_ms


@app.get("/api/script/lines/{line_id}/peaks")
def get_line_peaks(line_id: str, buckets: int = 600) -> Dict[str, Any]:
    """Forma de onda visual (somente leitura) da composição das faixas ATIVAS da fala."""
    buckets = max(50, min(2000, int(buckets)))
    _, line = state.elevenlabs._find_line_and_scene(state.project, line_id)
    if not line:
        return {"ok": False, "line_id": line_id, "peaks": [], "spoken": "Fala não encontrada."}
    sources: List[Tuple[str, int]] = []
    for trk in line.voice_tracks:
        if trk.enabled and trk.audio_file_path and Path(trk.audio_file_path).exists():
            sources.append((str(trk.audio_file_path), int(trk.time_offset_ms or 0)))
    if not sources and line.audio_path and Path(line.audio_path).exists():
        sources.append((str(line.audio_path), 0))
    span_ms = max(0, line.end_ms - line.start_ms)
    result: Optional[Tuple[List[List[float]], int]] = None
    if sources:
        key = (tuple(sources), buckets)
        with _PEAKS_CACHE_LOCK:
            cached = _PEAKS_CACHE.get(key)
        if cached is not None:
            result = cached
        else:
            result = _compute_line_peaks(sources, buckets)
            if result is not None:
                with _PEAKS_CACHE_LOCK:
                    if len(_PEAKS_CACHE) >= _PEAKS_CACHE_MAX:
                        _PEAKS_CACHE.pop(next(iter(_PEAKS_CACHE)))
                    _PEAKS_CACHE[key] = result
    if result is None:
        state.telemetry.record_event(
            {
                "category": "WAVEFORM_PEAKS_SERVED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Forma de onda indisponível (sem áudio) para a fala {line.id}",
                "details": {"line_id": line.id, "buckets": buckets, "has_audio": False},
            }
        )
        return {
            "ok": False,
            "line_id": line.id,
            "start_ms": line.start_ms,
            "end_ms": line.end_ms,
            "duration_ms": span_ms,
            "peaks": [],
        }
    peaks, duration_ms = result
    state.telemetry.record_event(
        {
            "category": "WAVEFORM_PEAKS_SERVED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Forma de onda da fala {line.id} servida ({buckets} colunas, {len(sources)} faixa(s))",
            "details": {"line_id": line.id, "buckets": buckets, "sources": len(sources), "duration_ms": duration_ms},
        }
    )
    return {
        "ok": True,
        "line_id": line.id,
        "start_ms": line.start_ms,
        "end_ms": line.end_ms,
        "duration_ms": duration_ms,
        "peaks": peaks,
    }



@app.post("/api/spatial/apply")
def apply_spatial(req: SpatialUpdateRequest) -> Dict[str, Any]:
    for act in state.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.id == req.line_id:
                    state.push_undo(f"Pintura acústica alterada para {req.preset.value}")
                    target_spk = (req.speaker or ln.last_generated_speaker or (ln.speakers[0] if ln.speakers else ln.speaker)).strip().upper()
                    target_track = None
                    for t in ln.voice_tracks:
                        if (t.speaker and t.speaker.strip().upper() == target_spk) or (t.id == ln.active_track_id and not req.speaker):
                            target_track = t
                            break
                    if target_track is None and ln.voice_tracks and not req.speaker:
                        target_track = ln.voice_tracks[0]
                    label_map = state.audio_engine.painter.PRESET_DESCRIPTIONS
                    prior_t = target_track.spatial_preset if target_track else ln.spatial_preset
                    prior_l = ln.spatial_preset
                    is_clearing = bool(req.clear or req.preset == SpatialPreset.CENTER_CLOSE)
                    if is_clearing:
                        # Limpar pintura acústica deve zerar todas as faixas do coro para impedir som residual movendo uma voz secundária.
                        for trk in ln.voice_tracks:
                            stack_spatial_preset_on_chain(
                                trk.fx_chain, SpatialPreset.CENTER_CLOSE, prior_preset=trk.spatial_preset, label_map=label_map, stack=False, clear=True,
                            )
                            trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
                            trk.spatial_explicitly_set = True
                            trk.fx_explicitly_set = True
                    elif req.stack:
                        if target_track:
                            stack_spatial_preset_on_chain(
                                target_track.fx_chain, req.preset, prior_preset=prior_t, label_map=label_map, stack=req.stack, clear=req.clear,
                            )
                            target_track.fx_explicitly_set = True
                    if target_track and not is_clearing:
                        target_track.spatial_preset = req.preset.value if hasattr(req.preset, "value") else str(req.preset)
                        target_track.spatial_explicitly_set = True

                    primary_spk = (ln.speakers[0] if ln.speakers else ln.speaker)
                    primary_spk = primary_spk.strip().upper() if primary_spk else ""
                    last_spk = ln.last_generated_speaker.strip().upper() if ln.last_generated_speaker else ""
                    stacked_list: List[str] = []
                    if is_clearing or (not ln.speakers or len(ln.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
                        if req.stack or is_clearing:
                            stacked_list = stack_spatial_preset_on_chain(
                                ln.fx_chain, req.preset, prior_preset=prior_l, label_map=label_map, stack=req.stack, clear=req.clear,
                            )
                            ln.fx_explicitly_set = True
                        ln.spatial_preset = req.preset
                        ln.spatial_explicitly_set = True
                    elif target_track:
                        stacked_list = extract_stacked_spatial_presets(target_track.spatial_preset, target_track.fx_chain)

                    cast_targets = list(dict.fromkeys([s.strip().upper() for s in (ln.speakers or []) if s and s.strip()])) if is_clearing else [target_spk]
                    if target_spk not in cast_targets:
                        cast_targets.append(target_spk)
                    for spk_item in cast_targets:
                        cast = state.project.voice_cast.get(spk_item)
                        if not cast:
                            found_k = next((k for k in state.project.voice_cast if k.upper() == spk_item), None)
                            if found_k:
                                cast = state.project.voice_cast[found_k]
                            elif spk_item == target_spk:
                                cast = VoiceCastMember(
                                    speaker=target_spk,
                                    voice_id="eleven-voice-1",
                                    voice_name="Adam",
                                )
                                state.project.voice_cast[target_spk] = cast
                        if cast:
                            prior_c = cast.spatial_preset
                            if req.stack or is_clearing:
                                stack_spatial_preset_on_chain(
                                    cast.fx_chain, req.preset, prior_preset=prior_c, label_map=label_map, stack=req.stack, clear=req.clear,
                                )
                            cast.spatial_preset = req.preset

                    state.audio_engine.invalidate_mix_cache()
                    desc = label_map.get(req.preset, req.preset.value if hasattr(req.preset, "value") else str(req.preset))
                    if not stacked_list:
                        stacked_list = extract_stacked_spatial_presets(req.preset, ln.fx_chain)
                    if len(stacked_list) > 1:
                        labels = " + ".join(
                            label_map.get(SpatialPreset(s), s) if s in [sp.value for sp in SpatialPreset] else s
                            for s in stacked_list
                        )
                        spoken = f"Pintura Acústica empilhada para {target_spk}: {labels} (também editável no Rack VST Alt+4)."
                    else:
                        spoken = f"Pintura Acústica do personagem {target_spk}: {desc}."
                    state.telemetry.record_event(
                        {
                            "category": "STATE_MUTATION",
                            "source": "BACKEND",
                            "active_panel": "SCRIPT",
                            "cursor_ms": state.project.cursor_ms,
                            "summary": spoken,
                            "details": {"line_id": ln.id, "preset": req.preset.value, "speaker": target_spk, "stacked_presets": stacked_list},
                        }
                    )
                    state.auto_save()
                    return {"ok": True, "project": state.project.model_dump(), "spoken": spoken, "stacked_presets": stacked_list}
    return {"ok": False, "spoken": "Fala não encontrada."}


@app.get("/api/inspect")
def inspect_moment(cursor_ms: Optional[int] = None) -> Dict[str, Any]:
    return state.audio_engine.inspect_active_moment(state.project, cursor_ms)


@app.get("/api/mix/summary")
def mix_health_summary() -> Dict[str, Any]:
    _, _, report = state.audio_engine.render_full_mix(state.project)
    return report



def _resolve_target_fx_chain(target_type: Optional[str], target_id: Optional[str], layer: Optional[StemLayer] = None) -> Tuple[Optional[List[PluginInstance]], str]:
    tt = str(target_type or "").strip().upper()
    if tt == "MASTER":
        return state.project.master_fx_chain, "MASTER"
    if tt in ("BUS", "STEM"):
        eff_layer = layer
        if eff_layer is None and target_id:
            for sl in StemLayer:
                if sl.value.upper() == str(target_id).strip().upper() or sl.name.upper() == str(target_id).strip().upper():
                    eff_layer = sl
                    break
            if eff_layer is None:
                return None, f"Camada {target_id} não encontrada"
        eff_layer = eff_layer or StemLayer.VOICES
        bus = state.project.stems.get(eff_layer) or state.project.stems.get(eff_layer.value)
        if bus is None:
            bus = StemBusConfig(layer=eff_layer, name=f"Camada {eff_layer.value}")
            state.project.stems[eff_layer] = bus
        return bus.fx_chain, f"Camada {eff_layer.value}"
    if tt == "CHARACTER":
        if target_id and target_id in state.project.voice_cast:
            return state.project.voice_cast[target_id].fx_chain, f"Personagem {target_id}"
        found = next((c for k, c in state.project.voice_cast.items() if k.upper() == str(target_id).upper()), None)
        if found:
            return found.fx_chain, f"Personagem {found.speaker}"
        return None, "Personagem não encontrado"
    if tt == "LINE":
        for act in state.project.acts:
            for scn in act.scenes:
                for ln in scn.lines:
                    if ln.id == target_id:
                        return ln.fx_chain, f"Fala {ln.id}"
        return None, "Fala não encontrada"
    if tt == "TRACK":
        raw_id = str(target_id or "")
        if "::" not in raw_id:
            return None, "Faixa não encontrada"
        line_id, track_id = raw_id.split("::", 1)
        _, ln = state.elevenlabs._find_line_and_scene(state.project, line_id)
        if ln is None:
            return None, "Fala não encontrada"
        trk = next((t for t in ln.voice_tracks if t.id == track_id), None)
        if trk is None:
            return None, "Faixa não encontrada"
        if not getattr(trk, "fx_explicitly_set", False):
            if not trk.fx_chain and ln.fx_chain:
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in ln.fx_chain]
            trk.fx_explicitly_set = True
        return trk.fx_chain, f"Faixa {trk.label} ({ln.speaker})"
    if tt == "EVENT":
        for act in state.project.acts:
            for scn in act.scenes:
                for ev in scn.scene_events:
                    if ev.id == target_id:
                        return ev.fx_chain, f"Evento {ev.id}"
        return None, "Evento não encontrado"
    if tt and tt not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        return None, "UNKNOWN_TARGET"
    eff_layer = layer or StemLayer.VOICES
    bus = state.project.stems.get(eff_layer)
    if bus:
        return bus.fx_chain, f"Camada {eff_layer.value}"
    return None, "Camada não encontrada"


def _sync_line_fx_chain_to_selected_lines(
    primary_line_id: Optional[str], line_ids: Optional[List[str]], reset_explicit_tracks: bool = False
) -> int:
    """Propaga a cadeia de efeitos de `primary_line_id` para as demais falas selecionadas em `line_ids`."""
    if not primary_line_id or not line_ids:
        return 0
    _, primary_ln = state.elevenlabs._find_line_and_scene(state.project, primary_line_id)
    if primary_ln is None:
        return 0
    has_painter = any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in primary_ln.fx_chain)
    synced_extra = 0
    for lid in line_ids:
        if not lid or lid == primary_ln.id:
            continue
        _, ln = state.elevenlabs._find_line_and_scene(state.project, lid)
        if ln is None:
            continue
        ln.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in primary_ln.fx_chain]
        ln.fx_explicitly_set = True
        ln.spatial_explicitly_set = has_painter or bool(primary_ln.spatial_explicitly_set)
        if not has_painter:
            ln.spatial_preset = SpatialPreset.CENTER_CLOSE
        for trk in ln.voice_tracks:
            if reset_explicit_tracks or not getattr(trk, "fx_explicitly_set", False):
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in primary_ln.fx_chain]
                if reset_explicit_tracks:
                    trk.fx_explicitly_set = True
                if not has_painter:
                    trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
        synced_extra += 1
    return synced_extra


@app.post("/api/vst/add")
def add_plugin_to_layer(req: AddPluginRequest) -> Dict[str, Any]:
    target_t = str(req.target_type or "").upper()
    if target_t and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        raise HTTPException(status_code=400, detail=f"Invalid target_type: {req.target_type}")

    saved_redo = state.push_undo("Adição de plugin na cadeia")
    inst = state.audio_engine.vst_host.create_plugin_instance(req.plugin_id)

    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None and target_t in ("CHARACTER", "LINE", "TRACK", "EVENT", "BUS", "STEM"):
        state.rollback_last_undo(saved_redo)
        raise HTTPException(status_code=404, detail=desc)
    if chain is not None:
        chain.append(inst)
        if target_t == "LINE" and req.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID:
            for act in state.project.acts:
                for scn in act.scenes:
                    for ln in scn.lines:
                        if ln.id == req.target_id:
                            ln.fx_explicitly_set = True
                            ln.spatial_explicitly_set = True
                            break
        if target_t == "LINE" and req.line_ids:
            _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
        state.audio_engine.invalidate_mix_cache()
        if target_t in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
            gain_note = "com Auto-Gain Match ativo." if inst.auto_gain_match else "com envelope e dinâmica preservados (Auto-Gain Match desativado)."
            extra_lbl = f" (+{len([l for l in (req.line_ids or []) if l and l != req.target_id])} selecionada(s))" if target_t == "LINE" and len([l for l in (req.line_ids or []) if l and l != req.target_id]) > 0 else ""
            spoken_t = f"Plugin '{inst.name}' adicionado em {desc}{extra_lbl} {gain_note}"
            state.telemetry.record_event(
                {
                    "category": "STATE_MUTATION",
                    "source": "BACKEND",
                    "active_panel": req.active_panel,
                    "cursor_ms": state.project.cursor_ms,
                    "summary": spoken_t,
                    "details": {
                        "target_type": target_t,
                        "target_id": req.target_id,
                        "instance_id": inst.instance_id,
                        "plugin_id": inst.plugin_id,
                        "plugin_name": inst.name,
                        "line_ids": req.line_ids,
                    },
                }
            )
            state.auto_save()
            return {"ok": True, "instance_id": inst.instance_id, "plugin_id": inst.plugin_id, "instance": inst.model_dump(), "project": state.project.model_dump(), "spoken": spoken_t}

    eff_layer = req.layer or StemLayer.VOICES
    if eff_layer in state.project.stems and inst not in state.project.stems[eff_layer].fx_chain:
        state.project.stems[eff_layer].fx_chain.append(inst)
    state.audio_engine.invalidate_mix_cache()

    target_spk = None
    if eff_layer == StemLayer.VOICES:
        active_line = None
        if state.project.selected_line_id:
            _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
        if not active_line:
            _, active_line = state.audio_engine.find_line_by_cursor(state.project, state.project.cursor_ms)
        if not active_line and state.project.acts and state.project.acts[0].scenes and state.project.acts[0].scenes[0].lines:
            active_line = state.project.acts[0].scenes[0].lines[0]

        if active_line:
            target_spk = (req.speaker or active_line.last_generated_speaker or (active_line.speakers[0] if active_line.speakers else active_line.speaker)).strip().upper()
            primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
            primary_spk = primary_spk.strip().upper() if primary_spk else ""
            last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
            if (
                (not active_line.speakers or len(active_line.speakers) <= 1)
                or target_spk == primary_spk
                or (last_spk and target_spk == last_spk)
                or (req.speaker and req.speaker.strip().upper() == (active_line.speaker or "").strip().upper())
            ):
                active_line.fx_explicitly_set = True
                inst_line = PluginInstance.model_validate(inst.model_dump())
                active_line.fx_chain.append(inst_line)

            target_track = None
            for t in active_line.voice_tracks:
                if (t.speaker and t.speaker.strip().upper() == target_spk) or (t.id == active_line.active_track_id and not req.speaker):
                    target_track = t
                    break
            if target_track is None and active_line.voice_tracks and not req.speaker:
                target_track = active_line.voice_tracks[0]
            if target_track:
                target_track.fx_explicitly_set = True
                target_track.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))

            cast = state.project.voice_cast.get(target_spk)
            if not cast:
                found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
                if found_k:
                    cast = state.project.voice_cast[found_k]
                else:
                    cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                    state.project.voice_cast[target_spk] = cast
            if cast:
                cast.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
        elif req.speaker:
            target_spk = req.speaker.strip().upper()
            cast = state.project.voice_cast.get(target_spk)
            if not cast:
                found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
                if found_k:
                    cast = state.project.voice_cast[found_k]
                else:
                    cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                    state.project.voice_cast[target_spk] = cast
            if cast:
                cast.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))

    if target_spk:
        spoken = f"Plugin '{inst.name}' adicionado aos efeitos do personagem {target_spk} com Auto-Gain Match ativo."
    else:
        spoken = f"Plugin '{inst.name}' adicionado na {state.project.stems[eff_layer].name} com Auto-Gain Match ativo."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": eff_layer.value,
                "instance_id": inst.instance_id,
                "plugin_id": inst.plugin_id,
                "plugin_name": inst.name,
                "speaker": target_spk,
            },
        }
    )
    state.auto_save()
    return {"ok": True, "instance": inst.model_dump(), "project": state.project.model_dump(), "spoken": spoken}


@app.post("/api/vst/param")
def update_plugin_param(req: PluginParamUpdateRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None:
        return {"ok": False, "spoken": f"Alvo não encontrado: {desc}."}
    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").strip().upper()
    for inst in chain:
        if inst.instance_id == req.instance_id:
            for p in inst.parameters:
                if p.id == req.param_id:
                    state.push_undo("Ajuste de parâmetro de plugin")
                    p.value = max(p.min_value, min(p.max_value, req.value))
                    if target_t == "LINE" and req.line_ids:
                        _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
                    state.audio_engine.invalidate_mix_cache()

                    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
                        active_line = None
                        if state.project.selected_line_id:
                            _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
                        target_spk = None
                        if active_line:
                            target_spk = (req.speaker or active_line.last_generated_speaker or (active_line.speakers[0] if active_line.speakers else active_line.speaker)).strip().upper()
                            cast = state.project.voice_cast.get(target_spk)
                            primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
                            primary_spk = primary_spk.strip().upper() if primary_spk else ""
                            last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
                            if (not active_line.speakers or len(active_line.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
                                for p_inst in active_line.fx_chain:
                                    if p_inst.instance_id == req.instance_id or p_inst.plugin_id == getattr(inst, "plugin_id", ""):
                                        for param in p_inst.parameters:
                                            if param.id == req.param_id:
                                                param.value = p.value
                            for trk in active_line.voice_tracks:
                                if not req.speaker or (trk.speaker and trk.speaker.strip().upper() == target_spk):
                                    for p_inst in trk.fx_chain:
                                        if p_inst.instance_id == req.instance_id or p_inst.plugin_id == getattr(inst, "plugin_id", ""):
                                            for param in p_inst.parameters:
                                                if param.id == req.param_id:
                                                    param.value = p.value
                            if cast:
                                for p_inst in cast.fx_chain:
                                    if p_inst.instance_id == req.instance_id or p_inst.plugin_id == getattr(inst, "plugin_id", ""):
                                        for param in p_inst.parameters:
                                            if param.id == req.param_id:
                                                param.value = p.value
                        elif req.speaker:
                            target_spk = req.speaker.strip().upper()
                            cast = state.project.voice_cast.get(target_spk)
                            if cast:
                                for p_inst in cast.fx_chain:
                                    if p_inst.instance_id == req.instance_id or p_inst.plugin_id == getattr(inst, "plugin_id", ""):
                                        for param in p_inst.parameters:
                                            if param.id == req.param_id:
                                                param.value = p.value

                    spoken = f"{p.name}: {p.value} {p.unit}"
                    state.telemetry.record_event(
                        {
                            "category": "STATE_MUTATION",
                            "source": "BACKEND",
                            "active_panel": req.active_panel,
                            "cursor_ms": state.project.cursor_ms,
                            "summary": spoken,
                            "details": {
                                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                                "target_type": req.target_type,
                                "instance_id": req.instance_id,
                                "param_id": req.param_id,
                                "value": p.value,
                            },
                        }
                    )
                    state.auto_save()
                    return {"ok": True, "project": state.project.model_dump(), "spoken": spoken}
    return {"ok": False, "spoken": "Parâmetro não encontrado."}


def _audio_to_b64_wav(audio: np.ndarray, sr: int = 44100) -> str:
    buf = io.BytesIO()
    if audio.ndim == 1:
        stereo = np.column_stack([audio, audio]).astype(np.float32)
    else:
        stereo = audio.astype(np.float32)
    sf.write(buf, np.clip(stereo, -1.0, 1.0), sr, format="WAV", subtype="PCM_16")
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


@app.post("/api/vst/bypass")
def bypass_plugin(req: VstBypassRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "status": "error", "spoken": f"Nenhum plugin encontrado em {desc}."}

    target_inst = None
    if req.instance_id:
        target_inst = next((i for i in chain if i.instance_id == req.instance_id), None)
    elif req.plugin_id:
        target_inst = next((i for i in chain if i.plugin_id == req.plugin_id or req.plugin_id in i.instance_id), None)
    if not target_inst and chain:
        target_inst = chain[0]

    if not target_inst:
        return {"ok": False, "status": "error", "spoken": "Nenhum plugin encontrado na cadeia para alternar bypass."}

    state.push_undo("Bypass de plugin")
    if req.bypassed is not None:
        target_inst.bypassed = req.bypassed
    else:
        target_inst.bypassed = not target_inst.bypassed

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "CHARACTER", "LINE", "TRACK", "EVENT"):
        active_line = None
        if state.project.selected_line_id:
            _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
        if active_line:
            target_spk = (req.speaker or active_line.last_generated_speaker or (active_line.speakers[0] if active_line.speakers else active_line.speaker)).strip().upper()
            primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
            primary_spk = primary_spk.strip().upper() if primary_spk else ""
            last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
            if (not active_line.speakers or len(active_line.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
                for p_inst in active_line.fx_chain:
                    if p_inst.instance_id == target_inst.instance_id or p_inst.plugin_id == target_inst.plugin_id:
                        p_inst.bypassed = target_inst.bypassed
            for trk in active_line.voice_tracks:
                if not req.speaker or (trk.speaker and trk.speaker.strip().upper() == target_spk):
                    for p_inst in trk.fx_chain:
                        if p_inst.instance_id == target_inst.instance_id or p_inst.plugin_id == target_inst.plugin_id:
                            p_inst.bypassed = target_inst.bypassed
            cast = state.project.voice_cast.get(target_spk)
            if cast:
                for p_inst in cast.fx_chain:
                    if p_inst.instance_id == target_inst.instance_id or p_inst.plugin_id == target_inst.plugin_id:
                        p_inst.bypassed = target_inst.bypassed

    state.audio_engine.invalidate_mix_cache()
    auto_gain_db = target_inst.compensation_gain_db if target_inst.auto_gain_match else 0.0
    status_str = "BYPASS (Desligado)" if target_inst.bypassed else "ATIVO (Ligado)"
    spoken = f"Plugin '{target_inst.name}' em {desc}: {status_str}."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "VST_RACK",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "plugin_id": target_inst.plugin_id,
                "instance_id": target_inst.instance_id,
                "bypassed": target_inst.bypassed,
                "target_type": req.target_type,
            },
        }
    )
    state.auto_save()
    return {
        "status": "ok",
        "ok": True,
        "instance_id": target_inst.instance_id,
        "bypassed": target_inst.bypassed,
        "auto_gain_db": auto_gain_db,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/vst/probe-compression")
def probe_compression(req: VstProbeCompressionRequest = VstProbeCompressionRequest()) -> Dict[str, Any]:
    layer = req.layer
    if layer is None and req.stem:
        for sl in StemLayer:
            if sl.value == req.stem or sl.name == req.stem:
                layer = sl
                break
    layer = layer or StemLayer.VOICES

    bus = state.project.stems.get(layer)
    voice_bus, bg_bus, _ = state.audio_engine.render_full_mix(state.project)
    audio = voice_bus if layer == StemLayer.VOICES else bg_bus

    comp_inst = None
    if bus:
        comp_inst = next(
            (i for i in bus.fx_chain if "comp" in i.plugin_id.lower() or "dinam" in str(i).lower()),
            None,
        )

    thresh_db = -18.0
    ratio = 3.0
    if comp_inst:
        params = {p.id: p.value for p in comp_inst.parameters}
        thresh_db = params.get("threshold_db", -18.0)
        ratio = max(1.0, params.get("ratio", 3.0))

    if audio.size > 0:
        mono = np.mean(audio, axis=1) if audio.ndim > 1 else audio
        mono_slice = mono[: int(state.audio_engine.sr * 1.5)]
        abs_sig = np.maximum(np.abs(mono_slice), 1e-6)
        thresh_lin = 10.0 ** (thresh_db / 20.0)
        over = abs_sig > thresh_lin
        gr_curve = np.zeros_like(abs_sig)
        if np.any(over):
            db_over = 20.0 * np.log10(abs_sig[over] / thresh_lin)
            gr_curve[over] = -(db_over - (db_over / ratio))
    else:
        gr_curve = np.linspace(0.0, -8.0, 100, dtype=np.float32)

    avg_gr = float(np.mean(np.abs(gr_curve))) if gr_curve.size > 0 else 3.5
    probe_tone = state.audio_engine.dsp.synthesize_gain_reduction_probe(gr_curve, duration_ms=500)
    state.audio_engine._play_buffer_nonblocking(probe_tone)
    b64_audio = _audio_to_b64_wav(probe_tone, state.audio_engine.sr)

    spoken = f"Sonda de Compressão ({bus.name if bus else layer.value}): atenuação média de {avg_gr:.1f} dB."
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "VST_RACK",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"layer": layer.value, "gain_reduction_db": round(avg_gr, 1)},
        }
    )
    return {
        "status": "ok",
        "ok": True,
        "gain_reduction_db": round(avg_gr, 1),
        "probe_audio_b64": b64_audio,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/vst/probe-eq-solo")
def probe_eq_solo(req: VstProbeEqSoloRequest) -> Dict[str, Any]:
    layer = req.layer
    if layer is None and req.stem:
        for sl in StemLayer:
            if sl.value == req.stem or sl.name == req.stem:
                layer = sl
                break
    layer = layer or StemLayer.VOICES

    bus = state.project.stems.get(layer)
    voice_bus, bg_bus, _ = state.audio_engine.render_full_mix(state.project)
    raw_stem = voice_bus if layer == StemLayer.VOICES else bg_bus
    if raw_stem.size == 0 or np.all(raw_stem == 0):
        dur = int(state.audio_engine.sr * 0.8)
        t = np.linspace(0, 0.8, dur, endpoint=False, dtype=np.float32)
        syn = 0.25 * (
            np.sin(2 * np.pi * 220 * t)
            + 0.2 * np.sin(2 * np.pi * 440 * t)
            + 0.15 * np.sin(2 * np.pi * 880 * t)
            + 0.1 * np.sin(2 * np.pi * 1760 * t)
        )
        raw_stem = np.column_stack([syn, syn]).astype(np.float32)

    solo_audio = state.audio_engine.dsp.apply_eq_band_solo(
        raw_stem[: int(state.audio_engine.sr * 1.2)],
        center_hz=req.freq_hz,
        q=req.q,
    )
    state.audio_engine._play_buffer_nonblocking(solo_audio)
    b64_audio = _audio_to_b64_wav(solo_audio, state.audio_engine.sr)

    spoken = f"Solo de Banda de EQ em {req.freq_hz:.0f} Hz (Q={req.q:.1f}) na {bus.name if bus else layer.value}."
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "VST_RACK",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"layer": layer.value, "freq_hz": req.freq_hz, "q": req.q},
        }
    )
    return {
        "status": "ok",
        "ok": True,
        "freq_hz": req.freq_hz,
        "q": req.q,
        "probe_audio_b64": b64_audio,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


def _sync_voice_fx_chain_from_bus(bus_chain: List[PluginInstance], speaker: Optional[str] = None) -> Optional[str]:
    """Sincroniza a cadeia de plugins (fx_chain) do personagem/fala ativa quando a camada é VOICES."""
    active_line = None
    if state.project.selected_line_id:
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
    target_spk = None
    if active_line:
        target_spk = (
            speaker
            or active_line.last_generated_speaker
            or (active_line.speakers[0] if active_line.speakers else active_line.speaker)
        ).strip().upper()
        primary_spk = (active_line.speakers[0] if active_line.speakers else active_line.speaker)
        primary_spk = primary_spk.strip().upper() if primary_spk else ""
        last_spk = active_line.last_generated_speaker.strip().upper() if active_line.last_generated_speaker else ""
        if (not active_line.speakers or len(active_line.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
            active_line.fx_explicitly_set = True
            active_line.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
        for trk in active_line.voice_tracks:
            if not speaker or (trk.speaker and trk.speaker.strip().upper() == target_spk):
                trk.fx_explicitly_set = True
                trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
        cast = state.project.voice_cast.get(target_spk)
        if not cast:
            found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            cast.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
    elif speaker:
        target_spk = speaker.strip().upper()
        cast = state.project.voice_cast.get(target_spk)
        if not cast:
            found_k = next((k for k in state.project.voice_cast if k.upper() == target_spk), None)
            if found_k:
                cast = state.project.voice_cast[found_k]
        if cast:
            cast.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in bus_chain]
    return target_spk


@app.post("/api/vst/remove")
def remove_plugin_from_layer(req: VstRemovePluginRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc} para remover."}

    target_idx = -1
    if req.instance_id:
        target_idx = next((i for i, p in enumerate(chain) if p.instance_id == req.instance_id), -1)
    if target_idx < 0 and req.plugin_id:
        target_idx = next((i for i, p in enumerate(chain) if p.plugin_id == req.plugin_id), -1)
    if target_idx < 0:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia ativa."}

    removed_inst = chain[target_idx]
    state.push_undo(f"Remoção do plugin '{removed_inst.name}' da cadeia")
    chain.pop(target_idx)

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "CHARACTER", "LINE", "TRACK", "EVENT"):
        _sync_voice_fx_chain_from_bus(chain, req.speaker)

    if removed_inst.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and not any(
        p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain
    ):
        t_type = str(req.target_type or "").upper()
        if t_type == "CHARACTER" and req.target_id:
            t_key = req.target_id.strip().upper()
            cast_m = state.project.voice_cast.get(t_key) or next(
                (v for k, v in state.project.voice_cast.items() if k.upper() == t_key), None
            )
            if cast_m is not None:
                cast_m.spatial_preset = SpatialPreset.CENTER_CLOSE
        elif t_type == "TRACK" and req.target_id and "::" in str(req.target_id):
            t_lid, t_tid = str(req.target_id).split("::", 1)
            _, t_ln = state.elevenlabs._find_line_and_scene(state.project, t_lid)
            if t_ln is not None:
                for trk in t_ln.voice_tracks:
                    if trk.id == t_tid:
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
        else:
            target_lid = req.target_id if t_type == "LINE" and req.target_id else state.project.selected_line_id
            if target_lid:
                _, active_line = state.elevenlabs._find_line_and_scene(state.project, target_lid)
                if active_line is not None:
                    active_line.spatial_preset = SpatialPreset.CENTER_CLOSE
                    for trk in active_line.voice_tracks:
                        trk.fx_chain[:] = [p for p in (trk.fx_chain or []) if p.plugin_id != ACOUSTIC_PAINTER_PLUGIN_ID]
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
                    for spk_name in (active_line.speakers or [active_line.speaker]):
                        s_key = (spk_name or "").strip().upper()
                        cast_m = state.project.voice_cast.get(s_key) or next(
                            (v for k, v in state.project.voice_cast.items() if k.upper() == s_key), None
                        )
                        if cast_m is not None and not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in (cast_m.fx_chain or [])):
                            cast_m.spatial_preset = SpatialPreset.CENTER_CLOSE

    state.audio_engine.invalidate_mix_cache()
    spoken = (
        f"Plugin '{removed_inst.name}' removido da cadeia ({len(chain)} restante(s))."
        if chain
        else f"Plugin '{removed_inst.name}' removido. Cadeia de efeitos vazia."
    )
    state.telemetry.record_event(
        {
            "category": "VST_PLUGIN_REMOVED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "removed_instance_id": removed_inst.instance_id,
                "removed_plugin_id": removed_inst.plugin_id,
                "removed_name": removed_inst.name,
                "remaining_count": len(chain),
                "target_type": req.target_type,
            },
        }
    )
    state.auto_save()
    return {"ok": True, "instance_id": removed_inst.instance_id, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/vst/reorder")
def reorder_plugin_in_layer(req: VstReorderPluginRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc} para reordenar."}

    idx = next((i for i, p in enumerate(chain) if p.instance_id == req.instance_id), -1)
    if idx < 0:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia."}

    new_idx = idx + req.direction
    if new_idx < 0 or new_idx >= len(chain):
        return {"ok": False, "spoken": "Não é possível mover o plugin além dos limites da cadeia."}

    state.push_undo(f"Reordenação do plugin na cadeia {desc}")
    inst = chain.pop(idx)
    chain.insert(new_idx, inst)

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "CHARACTER", "LINE", "TRACK", "EVENT"):
        _sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    spoken = f"Plugin '{inst.name}' movido para a posição {new_idx + 1} de {len(chain)}."
    state.telemetry.record_event(
        {
            "category": "VST_REORDERED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "instance_id": req.instance_id,
                "old_index": idx,
                "new_index": new_idx,
                "target_type": req.target_type,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "instance_id": req.instance_id,
        "new_index": new_idx,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/vst/reset-param")
def reset_plugin_param(req: VstResetParamRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": f"Nenhum plugin em {desc}."}

    target_inst = next((p for p in chain if p.instance_id == req.instance_id), None)
    if not target_inst:
        return {"ok": False, "spoken": "Plugin não encontrado na cadeia."}

    default_inst = state.audio_engine.vst_host.create_plugin_instance(target_inst.plugin_id)
    default_map = {p.id: p.value for p in default_inst.parameters}

    if req.reset_all or not req.param_id:
        state.push_undo(f"Reset de todos os parâmetros do plugin '{target_inst.name}'")
        for p in target_inst.parameters:
            if p.id in default_map:
                p.value = default_map[p.id]
        spoken = f"Todos os parâmetros de '{target_inst.name}' restaurados para o padrão de fábrica."
    else:
        target_param = next((p for p in target_inst.parameters if p.id == req.param_id), None)
        if not target_param:
            return {"ok": False, "spoken": "Parâmetro não encontrado no plugin."}
        def_val = default_map.get(target_param.id, (target_param.min_value + target_param.max_value) / 2.0)
        state.push_undo(f"Reset do parâmetro '{target_param.name}' no plugin '{target_inst.name}'")
        target_param.value = def_val
        spoken = f"{target_param.name} restaurado para o padrão ({target_param.value} {target_param.unit}).".strip()

    eff_layer = req.layer or StemLayer.VOICES
    target_t = str(req.target_type or "").upper()
    if target_t == "LINE" and req.line_ids:
        _sync_line_fx_chain_to_selected_lines(req.target_id, req.line_ids)
    if eff_layer == StemLayer.VOICES and target_t not in ("MASTER", "BUS", "CHARACTER", "LINE", "TRACK", "EVENT"):
        _sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    state.telemetry.record_event(
        {
            "category": "VST_PARAM_RESET",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "instance_id": req.instance_id,
                "param_id": req.param_id,
                "reset_all": req.reset_all,
                "target_type": req.target_type,
            },
        }
    )
    state.auto_save()
    return {"ok": True, "spoken": spoken, "project": state.project.model_dump()}


from backend.engine.fx_chain_presets_catalog import FACTORY_FX_CHAIN_PRESETS


def _get_fx_presets_file() -> Path:
    return BASE_DIR / "data" / "fx_chain_presets.json"


def _load_all_fx_presets() -> List[Dict[str, Any]]:
    presets = [copy.deepcopy(p) for p in FACTORY_FX_CHAIN_PRESETS]
    f_path = _get_fx_presets_file()
    if f_path.exists():
        try:
            raw = json.loads(f_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                state.project_service.kv_repo.replace_user_fx_presets(raw)
                f_path.unlink(missing_ok=True)
        except Exception as _exc:
            _ = _exc
    for item in state.project_service.kv_repo.list_user_fx_presets():
        item["factory"] = False
        presets.append(item)
    return presets


def _save_user_fx_presets(user_presets: List[Dict[str, Any]]) -> None:
    f_path = _get_fx_presets_file()
    if f_path.exists():
        f_path.unlink(missing_ok=True)
    state.project_service.kv_repo.replace_user_fx_presets(user_presets)


@app.get("/api/vst/presets")
def list_vst_chain_presets() -> Dict[str, Any]:
    presets = _load_all_fx_presets()
    return {"ok": True, "count": len(presets), "presets": presets}


@app.post("/api/vst/presets/save")
def save_vst_chain_preset(req: VstPresetSaveRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None or not chain:
        return {"ok": False, "spoken": "A cadeia atual está vazia. Adicione pelo menos 1 plugin antes de salvar um preset."}

    clean_name = (req.name or "").strip()
    if not clean_name:
        return {"ok": False, "spoken": "Informe um nome para o preset de cadeia."}

    serialized_plugins: List[Dict[str, Any]] = []
    for inst in chain:
        serialized_plugins.append(
            {
                "plugin_id": inst.plugin_id,
                "bypassed": inst.bypassed,
                "auto_gain_match": inst.auto_gain_match,
                "params": {p.id: p.value for p in inst.parameters},
            }
        )

    all_current = _load_all_fx_presets()
    user_list = [p for p in all_current if not p.get("factory")]
    preset_id = f"user.{uuid.uuid4().hex[:8]}"
    new_entry = {
        "id": preset_id,
        "name": clean_name,
        "description": (req.description or f"{len(serialized_plugins)} plugin(s) salvos de {desc}").strip(),
        "factory": False,
        "plugins": serialized_plugins,
    }
    user_list.append(new_entry)
    _save_user_fx_presets(user_list)

    spoken = f"Preset de cadeia '{clean_name}' salvo com {len(serialized_plugins)} plugin(s)."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_SAVED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"preset_id": preset_id, "name": clean_name, "plugin_count": len(serialized_plugins)},
        }
    )
    return {"ok": True, "preset": new_entry, "presets": _load_all_fx_presets(), "spoken": spoken}


@app.post("/api/vst/presets/apply")
def apply_vst_chain_preset(req: VstPresetApplyRequest) -> Dict[str, Any]:
    chain, desc = _resolve_target_fx_chain(req.target_type, req.target_id, req.layer)
    if chain is None:
        return {"ok": False, "spoken": "Camada não encontrada."}

    presets = _load_all_fx_presets()
    target = next((p for p in presets if p["id"] == req.preset_id or p["name"].lower() == req.preset_id.lower()), None)
    if not target:
        return {"ok": False, "spoken": "Preset de cadeia não encontrado."}

    state.push_undo(f"Aplicação do preset de efeitos '{target['name']}'")
    new_instances: List[PluginInstance] = []
    for p_spec in target.get("plugins", []):
        pid = p_spec.get("plugin_id", "")
        if not pid:
            continue
        inst = state.audio_engine.vst_host.create_plugin_instance(pid)
        inst.bypassed = bool(p_spec.get("bypassed", False))
        default_agm = False if pid == ACOUSTIC_PAINTER_PLUGIN_ID else True
        inst.auto_gain_match = bool(p_spec.get("auto_gain_match", default_agm))
        param_overrides = p_spec.get("params", {}) or {}
        for param in inst.parameters:
            if param.id in param_overrides:
                param.value = max(param.min_value, min(param.max_value, float(param_overrides[param.id])))
        new_instances.append(inst)

    if req.replace_existing:
        chain.clear()
        chain.extend(new_instances)
    else:
        chain.extend(new_instances)

    eff_layer = req.layer or StemLayer.VOICES
    target_spk = None
    t_type_up = str(req.target_type or "").strip().upper()
    is_chorus_stage_preset = str(target.get("id", "")).startswith("factory.spatial_chorus_") or any(
        p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID
        and any(pm.id == "chorus_spread_pct" and abs(float(pm.value)) > 1e-4 for pm in (p.parameters or []))
        for p in chain
    )
    if t_type_up == "LINE" and req.target_id:
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, req.target_id)
        if active_line is not None:
            active_line.fx_explicitly_set = True
            active_line.spatial_explicitly_set = True
            has_painter = any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain)
            if not has_painter:
                active_line.spatial_preset = SpatialPreset.CENTER_CLOSE
            for trk in active_line.voice_tracks:
                if is_chorus_stage_preset or not getattr(trk, "fx_explicitly_set", False):
                    if is_chorus_stage_preset:
                        trk.fx_chain = []
                        trk.fx_explicitly_set = False
                        trk.pan = 0.0
                    else:
                        trk.fx_explicitly_set = True
                        trk.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in chain]
                    trk.spatial_explicitly_set = True
                    if not has_painter:
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
        if req.line_ids:
            _sync_line_fx_chain_to_selected_lines(
                req.target_id, req.line_ids, reset_explicit_tracks=False
            )
            if is_chorus_stage_preset:
                for lid in req.line_ids:
                    _, ln_extra = state.elevenlabs._find_line_and_scene(state.project, lid)
                    if ln_extra is not None:
                        for trk in ln_extra.voice_tracks:
                            trk.fx_chain = []
                            trk.fx_explicitly_set = False
                            trk.pan = 0.0
    elif t_type_up == "TRACK" and req.target_id and "::" in str(req.target_id):
        t_lid, t_tid = str(req.target_id).split("::", 1)
        _, active_line = state.elevenlabs._find_line_and_scene(state.project, t_lid)
        if active_line is not None:
            for trk in active_line.voice_tracks:
                if trk.id == t_tid:
                    trk.fx_explicitly_set = True
                    trk.spatial_explicitly_set = True
                    if not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain):
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
                    break
    elif eff_layer == StemLayer.VOICES and t_type_up not in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        target_spk = _sync_voice_fx_chain_from_bus(chain, req.speaker)

    state.audio_engine.invalidate_mix_cache()
    spoken = f"Preset '{target['name']}' aplicado ({len(new_instances)} plugins ativos)."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_APPLIED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "preset_id": target["id"],
                "preset_name": target["name"],
                "layer": eff_layer.value if hasattr(eff_layer, "value") else str(eff_layer),
                "target_type": req.target_type,
                "plugin_count": len(new_instances),
                "speaker": target_spk,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "preset": target,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/vst/presets/delete")
def delete_vst_chain_preset(req: VstPresetDeleteRequest) -> Dict[str, Any]:
    all_current = _load_all_fx_presets()
    target = next((p for p in all_current if p["id"] == req.preset_id), None)
    if not target:
        return {"ok": False, "spoken": "Preset não encontrado."}
    if target.get("factory"):
        return {"ok": False, "spoken": "Presets de fábrica não podem ser excluídos."}

    user_list = [p for p in all_current if not p.get("factory") and p["id"] != req.preset_id]
    _save_user_fx_presets(user_list)
    spoken = f"Preset '{target['name']}' excluído."
    state.telemetry.record_event(
        {
            "category": "VST_PRESET_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"preset_id": req.preset_id, "name": target["name"]},
        }
    )
    return {"ok": True, "presets": _load_all_fx_presets(), "spoken": spoken}


# --- Gerenciador Estrutural de Cenas (Pilar 5) ---

def _recalculate_all_scene_timings(project: ProjectModel) -> None:
    """Recalcula sequencialmente os timestamps das falas e palavras após reordenar/dividir/excluir cenas."""
    cursor_t = 0
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                dur = max(200, ln.end_ms - ln.start_ms)
                gap = int(ln.custom_gap_ms) if (getattr(ln, "timing_explicitly_set", False) and ln.custom_gap_ms is not None) else (0 if cursor_t == 0 else 280)
                new_start = max(0, cursor_t + gap)
                delta = new_start - ln.start_ms
                if delta != 0:
                    _shift_line_timing(ln, delta)
                ln.end_ms = ln.start_ms + dur
                cursor_t = ln.end_ms
    state.audio_engine._sync_line_durations_and_prevent_overlap(project)
    state.audio_engine.invalidate_mix_cache()


def _find_act_for_scene(project: ProjectModel, scene_id: Optional[str]) -> Tuple[Any, int]:
    for act in project.acts:
        for i, sc in enumerate(act.scenes):
            if sc.id == scene_id:
                return act, i
    return (project.acts[0], -1) if project.acts else (None, -1)


@app.post("/api/scenes/create")
def api_create_scene(req: SceneCreateRequest) -> Dict[str, Any]:
    if not state.project.acts:
        return {"ok": False, "spoken": "Nenhum ato encontrado no projeto."}
    anchor_id = req.anchor_scene_id or state.project.selected_scene_id
    act, anchor_idx = _find_act_for_scene(state.project, anchor_id)
    if anchor_idx < 0:
        anchor_idx = max(0, len(act.scenes) - 1)
    pos = "before" if str(req.position or "after").strip().lower() == "before" else "after"
    insert_idx = max(0, anchor_idx if pos == "before" else anchor_idx + 1)

    state.push_undo(f"Criação da cena '{req.title}'")
    new_sc_id = f"scene-{uuid.uuid4().hex[:6]}"
    spk = (req.initial_speaker or "NARRADOR").strip().upper()
    txt = (req.initial_text or "Nova cena iniciada.").strip()
    new_lines = state.whisper.parse_raw_script_into_lines(
        f"{spk}: {txt}",
        start_offset_ms=0,
        known_speakers=collect_known_speakers(state.project),
        default_speaker=spk,
    )
    _apply_cast_acoustic_inheritance(new_lines)

    new_scene = Scene(
        id=new_sc_id,
        title=(req.title or f"Cena {len(act.scenes) + 1}").strip(),
        environment_preset=req.environment_preset,
        crossfade_ms=max(0, int(req.crossfade_ms)),
        lines=new_lines,
        scene_events=[],
    )
    act.scenes.insert(insert_idx, new_scene)
    _recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = new_scene.id
    if new_scene.lines:
        state.project.selected_line_id = new_scene.lines[0].id
        state.project.selected_word_id = new_scene.lines[0].words[0].id if new_scene.lines[0].words else None
        state.project.cursor_ms = new_scene.lines[0].start_ms

    spoken = f"Cena '{new_scene.title}' criada ({insert_idx + 1} de {len(act.scenes)})."
    state.telemetry.record_event(
        {
            "category": "SCENE_CREATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"scene_id": new_scene.id, "title": new_scene.title, "index": insert_idx},
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "scene": new_scene.model_dump(),
        "scene_id": new_scene.id,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/scenes/update")
def api_update_scene(req: SceneUpdateRequest) -> Dict[str, Any]:
    target_sc = None
    for act in state.project.acts:
        for sc in act.scenes:
            if sc.id == req.scene_id:
                target_sc = sc
                break
        if target_sc:
            break
    if not target_sc:
        return {"ok": False, "spoken": "Cena não encontrada."}

    state.push_undo(f"Edição das propriedades da cena '{target_sc.title}'")
    if req.title is not None and req.title.strip():
        target_sc.title = req.title.strip()
    if req.environment_preset is not None:
        target_sc.environment_preset = req.environment_preset
    if req.crossfade_ms is not None:
        target_sc.crossfade_ms = max(0, min(15000, int(req.crossfade_ms)))

    state.audio_engine.invalidate_mix_cache()
    env_str = getattr(target_sc.environment_preset, "value", str(target_sc.environment_preset))
    spoken = (
        f"Cena '{target_sc.title}' atualizada "
        f"(Ambiente: {env_str}, Crossfade: {target_sc.crossfade_ms}ms)."
    )
    state.telemetry.record_event(
        {
            "category": "SCENE_UPDATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scene_id": target_sc.id,
                "title": target_sc.title,
                "environment_preset": env_str,
                "crossfade_ms": target_sc.crossfade_ms,
            },
        }
    )
    state.auto_save()
    return {"ok": True, "scene": target_sc.model_dump(), "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/scenes/split")
def api_split_scene(req: SceneSplitRequest) -> Dict[str, Any]:
    target_line_id = req.line_id or state.project.selected_line_id
    if not state.project.acts:
        return {"ok": False, "spoken": "Nenhum ato disponível."}
    act = None
    target_sc_idx = -1
    target_ln_idx = -1
    for a in state.project.acts:
        for s_idx, sc in enumerate(a.scenes):
            for l_idx, ln in enumerate(sc.lines):
                if ln.id == target_line_id:
                    act, target_sc_idx, target_ln_idx = a, s_idx, l_idx
                    break
            if target_sc_idx >= 0:
                break
        if target_sc_idx >= 0:
            break

    if target_sc_idx < 0 or act is None:
        return {"ok": False, "spoken": "Fala atual não encontrada para dividir a cena."}
    src_scene = act.scenes[target_sc_idx]
    if target_ln_idx <= 0:
        return {
            "ok": False,
            "spoken": "Posicione o cursor a partir da segunda fala da cena para dividi-la em duas.",
        }

    state.push_undo(f"Divisão da cena '{src_scene.title}'")
    lines_stay = src_scene.lines[:target_ln_idx]
    lines_move = src_scene.lines[target_ln_idx:]
    moved_word_ids = {w.id for ln in lines_move for w in ln.words}
    split_start_ms = lines_move[0].start_ms if lines_move else 0
    src_scene_start_ms = src_scene.lines[0].start_ms if src_scene.lines else 0

    new_sc_id = f"scene-{uuid.uuid4().hex[:6]}"
    new_title = (req.new_scene_title or f"{src_scene.title} (Parte 2)").strip()
    events_stay: List[AnchoredEvent] = []
    events_move: List[AnchoredEvent] = []
    for ev in src_scene.scene_events:
        if ev.anchor_word_id and ev.anchor_word_id in moved_word_ids:
            ev.scene_id = new_sc_id
            events_move.append(ev)
        elif not ev.anchor_word_id and (src_scene_start_ms + ev.offset_ms) >= split_start_ms:
            ev.offset_ms = max(0, (src_scene_start_ms + ev.offset_ms) - split_start_ms)
            ev.scene_id = new_sc_id
            events_move.append(ev)
        else:
            if getattr(ev, "end_anchor_word_id", None) in moved_word_ids:
                ev.end_anchor_word_id = None
                ev.end_line_id = None
            if getattr(ev, "automation_keyframes", None):
                ev.automation_keyframes = [
                    kf for kf in ev.automation_keyframes if kf.anchor_word_id not in moved_word_ids
                ]
            events_stay.append(ev)

    src_scene.lines = lines_stay
    src_scene.scene_events = events_stay
    new_scene = Scene(
        id=new_sc_id,
        title=new_title,
        environment_preset=src_scene.environment_preset,
        crossfade_ms=src_scene.crossfade_ms,
        lines=lines_move,
        scene_events=events_move,
    )
    act.scenes.insert(target_sc_idx + 1, new_scene)
    _recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = new_scene.id
    state.project.selected_line_id = new_scene.lines[0].id
    state.project.selected_word_id = new_scene.lines[0].words[0].id if new_scene.lines[0].words else None
    state.project.cursor_ms = new_scene.lines[0].start_ms

    spoken = (
        f"Cena dividida! Nova cena '{new_scene.title}' criada com {len(lines_move)} fala(s) "
        f"e {len(events_move)} efeito(s) ancorado(s)."
    )
    state.telemetry.record_event(
        {
            "category": "SCENE_SPLIT",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "source_scene_id": src_scene.id,
                "new_scene_id": new_scene.id,
                "new_title": new_scene.title,
                "moved_lines": len(lines_move),
                "moved_events": len(events_move),
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "new_scene_id": new_scene.id,
        "new_scene": new_scene.model_dump(),
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@app.post("/api/scenes/merge")
def api_merge_scenes(req: SceneMergeRequest) -> Dict[str, Any]:
    src_id = req.scene_id or state.project.selected_scene_id or (state.project.acts[0].scenes[0].id if state.project.acts and state.project.acts[0].scenes else None)
    act, idx = _find_act_for_scene(state.project, src_id)
    if act is None or len(act.scenes) < 2:
        return {"ok": False, "spoken": "O projeto precisa ter pelo menos 2 cenas para fundir."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    if req.target_scene_id:
        tgt_idx = next((i for i, sc in enumerate(act.scenes) if sc.id == req.target_scene_id), -1)
    else:
        tgt_idx = idx + 1 if idx + 1 < len(act.scenes) else idx - 1

    if tgt_idx < 0 or tgt_idx >= len(act.scenes) or tgt_idx == idx:
        return {"ok": False, "spoken": "Não há cena adjacente para fundir."}

    first_idx, second_idx = (idx, tgt_idx) if idx < tgt_idx else (tgt_idx, idx)
    sc_a = act.scenes[first_idx]
    sc_b = act.scenes[second_idx]

    state.push_undo(f"Fusão das cenas '{sc_a.title}' e '{sc_b.title}'")
    sc_a_start = sc_a.lines[0].start_ms if sc_a.lines else 0
    sc_b_start = sc_b.lines[0].start_ms if sc_b.lines else (sc_a.lines[-1].end_ms if sc_a.lines else sc_a_start)
    for ev in sc_b.scene_events:
        ev.scene_id = sc_a.id
        if ev.anchor_word_id is None:
            if sc_b.lines and sc_b.lines[0].words:
                ev.anchor_word_id = sc_b.lines[0].words[0].id
            else:
                ev.offset_ms = max(0, (sc_b_start - sc_a_start) + int(ev.offset_ms or 0))
        sc_a.scene_events.append(ev)
    sc_a.lines.extend(sc_b.lines)
    act.scenes.pop(second_idx)
    _recalculate_all_scene_timings(state.project)

    state.project.selected_scene_id = sc_a.id
    spoken = f"Cena '{sc_b.title}' fundida em '{sc_a.title}' ({len(sc_a.lines)} falas no total)."
    state.telemetry.record_event(
        {
            "category": "SCENE_MERGED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"kept_scene_id": sc_a.id, "merged_scene_id": sc_b.id, "total_lines": len(sc_a.lines)},
        }
    )
    state.auto_save()
    return {"ok": True, "scene_id": sc_a.id, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/scenes/reorder")
def api_reorder_scene(req: SceneReorderRequest) -> Dict[str, Any]:
    act, idx = _find_act_for_scene(state.project, req.scene_id)
    if act is None or len(act.scenes) < 2:
        return {"ok": False, "spoken": "O projeto precisa ter pelo menos 2 cenas para reordenar."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    step = -1 if int(req.direction) < 0 else 1
    new_idx = idx + step
    if new_idx < 0:
        return {"ok": False, "spoken": f"'{act.scenes[idx].title}' já é a primeira cena (1 de {len(act.scenes)})."}
    if new_idx >= len(act.scenes):
        return {"ok": False, "spoken": f"'{act.scenes[idx].title}' já é a última cena ({len(act.scenes)} de {len(act.scenes)})."}

    sc_title = act.scenes[idx].title
    state.push_undo(f"Reordenação da cena '{sc_title}'")
    act.scenes[idx], act.scenes[new_idx] = act.scenes[new_idx], act.scenes[idx]
    _recalculate_all_scene_timings(state.project)

    dir_str = "subiu" if step < 0 else "desceu"
    spoken = f"Cena '{sc_title}' {dir_str} para a posição {new_idx + 1} de {len(act.scenes)}."
    state.telemetry.record_event(
        {
            "category": "SCENE_REORDERED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"scene_id": req.scene_id, "old_index": idx, "new_index": new_idx},
        }
    )
    state.auto_save()
    return {"ok": True, "scene_id": req.scene_id, "new_index": new_idx, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/scenes/delete")
def api_delete_scene(req: SceneDeleteRequest) -> Dict[str, Any]:
    act, idx = _find_act_for_scene(state.project, req.scene_id)
    if act is None or len(act.scenes) <= 1:
        return {"ok": False, "spoken": "Não é possível excluir a única cena do projeto."}
    if idx < 0:
        return {"ok": False, "spoken": "Cena não encontrada."}

    del_sc = act.scenes[idx]
    del_line_ids = {ln.id for ln in del_sc.lines}
    del_word_ids = {w.id for ln in del_sc.lines for w in ln.words}
    for ln in del_sc.lines:
        for trk in ln.voice_tracks:
            del_word_ids.update(w.id for w in trk.words)
    state.push_undo(f"Exclusão da cena '{del_sc.title}'")
    act.scenes.pop(idx)
    _clear_dangling_event_refs(state.project, del_word_ids, del_line_ids)
    _recalculate_all_scene_timings(state.project)

    next_sc = act.scenes[min(idx, len(act.scenes) - 1)]
    state.project.selected_scene_id = next_sc.id
    if next_sc.lines:
        state.project.selected_line_id = next_sc.lines[0].id
        state.project.selected_word_id = next_sc.lines[0].words[0].id if next_sc.lines[0].words else None
        state.project.cursor_ms = next_sc.lines[0].start_ms

    spoken = f"Cena '{del_sc.title}' excluída. Foco movido para '{next_sc.title}'."
    state.telemetry.record_event(
        {
            "category": "SCENE_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"deleted_scene_id": del_sc.id, "deleted_title": del_sc.title, "next_scene_id": next_sc.id},
        }
    )
    state.auto_save()
    return {"ok": True, "deleted_scene_id": del_sc.id, "next_scene_id": next_sc.id, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/api/sfx/automation")
def api_upsert_automation_keyframe(req: AutomationKeyframeRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import upsert_event_automation_keyframe
    saved_redo = state.push_undo("Automação elástica em evento da cena")
    res = upsert_event_automation_keyframe(
        state.project, state.audio_engine, event_id=req.event_id, word_id=req.word_id, line_id=req.line_id,
        keyframe_id=req.keyframe_id, offset_ms=req.offset_ms, ramp_ms=req.ramp_ms, curve=req.curve,
        target_gain_db=req.target_gain_db, target_pan=req.target_pan, lowpass_hz=req.lowpass_hz,
        highpass_hz=req.highpass_hz, auto_preview=req.auto_preview,
    )
    if res.get("ok"):
        state.auto_save()
        state.telemetry.record_event({
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", ""), "details": res,
        })
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/sfx/automation/remove")
def api_remove_automation_keyframe(event_id: str, keyframe_id: str) -> Dict[str, Any]:
    from backend.services.studio_pro_service import remove_event_automation_keyframe
    saved_redo = state.push_undo("Remover ponto de automação")
    res = remove_event_automation_keyframe(state.project, state.audio_engine, event_id, keyframe_id)
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/sfx/automation/preview")
def api_preview_automation_ramp(event_id: str, keyframe_id: Optional[str] = None) -> Dict[str, Any]:
    from backend.services.studio_pro_service import preview_automation_ramp
    return preview_automation_ramp(state.project, state.audio_engine, event_id, keyframe_id)


@app.post("/api/script/hygiene")
def api_set_line_hygiene(req: LineHygieneRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import cycle_or_set_line_hygiene
    saved_redo = state.push_undo("Ajustar higiene acústica da fala")
    res = cycle_or_set_line_hygiene(
        state.project, state.audio_engine, line_id=req.line_id, mode=req.mode,
        direction=req.direction, apply_to_cast=req.apply_to_cast,
    )
    if res.get("ok"):
        state.auto_save()
        state.telemetry.record_event({
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", ""), "details": res,
        })
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/project/metadata")
def api_update_publication_metadata(req: PublicationMetadataRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import update_publication_metadata
    saved_redo = state.push_undo("Atualizar ficha técnica e metadados")
    res = update_publication_metadata(state.project, req.model_dump())
    if res.get("ok", True):
        state.auto_save()
        state.telemetry.record_event({
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", ""), "details": res,
        })
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@app.post("/api/command")
def run_natural_command(req: CommandRequest) -> Dict[str, Any]:
    cmd_norm = _normalize_command_for_undo(req.command)
    is_readonly, is_self_undo = _classify_natural_command(cmd_norm)
    pushed_undo = False
    saved_redo: Optional[List[Dict[str, Any]]] = None
    if cmd_norm and not is_readonly and not is_self_undo:
        saved_redo = state.push_undo(f"Comando da paleta: {req.command}")
        pushed_undo = True
    res = state.cmd_parser.execute(req.command, state.project)
    is_effective_readonly = is_readonly or (res.get("action") in _READONLY_CMD_ACTIONS)
    if (not res.get("ok", True) or is_effective_readonly) and pushed_undo:
        state.rollback_last_undo(saved_redo)
    if res.get("ok", True) and not is_effective_readonly and res.get("action") not in (None, "PROJECT_OPENED"):
        state.auto_save()
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "COMMAND_PALETTE",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Comando '{req.command}' -> {res.get('spoken')}",
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


# --- MODO DEBUG E CAIXA-PRETA PARA AGENTES DE IA (Agent Inspection Bridge) ---
@app.post("/agent/diagnostic/toggle")
def toggle_agent_diagnostic(req: TelemetryToggleRequest) -> Dict[str, Any]:
    state.project.settings.agent_diagnostic_enabled = req.enabled
    status = state.telemetry.set_enabled(req.enabled, reason=req.reason)
    if req.enabled:
        state.diag_daemon.start(
            get_project_cb=lambda: state.project,
            audio_engine=state.audio_engine,
            command_parser=state.cmd_parser,
        )
    else:
        state.diag_daemon.stop()

    spoken = (
        "Modo Debug ativado. Tudo o que você fizer será registrado na Caixa-Preta para análise."
        if req.enabled
        else "Modo Debug desativado."
    )
    state.auto_save()
    return {**status, "spoken": spoken, "project": state.project.model_dump()}


@app.post("/agent/diagnostic/event")
def record_frontend_diagnostic_event(event: Dict[str, Any]) -> Dict[str, Any]:
    recorded = state.telemetry.record_event(event)
    return {"recorded": recorded is not None}


@app.post("/agent/diagnostic/flag-bug")
def flag_user_bug(req: BugFlagRequest) -> Dict[str, Any]:
    evt = state.telemetry.flag_user_bug(
        note=req.note,
        active_panel=req.active_panel,
        cursor_ms=state.project.cursor_ms,
        project_snapshot=state.project.model_dump(),
    )
    return {
        "ok": True,
        "event_id": evt.event_id,
        "spoken": f"Marcador de Bug F12 gravado para o Agente de IA: {req.note}",
    }


@app.get("/agent/diagnostic/summary")
def get_agent_diagnostic_summary() -> Dict[str, Any]:
    return state.telemetry.get_agent_summary()


@app.get("/agent/diagnostic/timeline")
def get_agent_diagnostic_timeline(last_n: int = 100, category: Optional[str] = None) -> Dict[str, Any]:
    return {
        "enabled": state.telemetry.enabled,
        "events": state.telemetry.get_timeline(last_n=last_n, category=category),
    }


@app.get("/agent/diagnostic/snapshot")
def get_agent_diagnostic_snapshot() -> Dict[str, Any]:
    return {
        "telemetry_enabled": state.telemetry.enabled,
        "project": state.project.model_dump(),
        "recent_anomalies": [a.model_dump() for a in state.telemetry.detected_anomalies[-10:]],
        "user_bug_markers": [m.model_dump() for m in state.telemetry.user_bug_markers],
    }


@app.post("/agent/diagnostic/simulate")
def run_diagnostic_simulation(req: SimulationApiRequest) -> Dict[str, Any]:
    raw_steps = [s.model_dump() for s in req.steps]
    return state.telemetry.simulate_steps(
        project=state.project,
        audio_engine=state.audio_engine,
        command_parser=state.cmd_parser,
        steps=raw_steps,
        scenario_name=req.scenario_name or "Simulação de Diagnóstico",
        app_state=state,
    )


@app.post("/agent/diagnostic/clear")
def clear_agent_diagnostic_logs() -> Dict[str, Any]:
    return state.telemetry.clear_logs()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "TELEMETRY_EVENT":
                state.telemetry.record_event(msg.get("payload", {}))
            elif kind == "CURSOR_UPDATE":
                state.project.cursor_ms = int(msg.get("cursor_ms", 0))
                state.project.selected_word_id = msg.get("word_id", state.project.selected_word_id)
                await ws.send_json({"type": "ACK", "cursor_ms": state.project.cursor_ms})
    except WebSocketDisconnect as _exc:
        _ = _exc
